// 根组件集成测试: 使用模拟 API 验证队列加载、详情联动和错误提示.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ListingTaskDetail, ListingTaskSummary } from "../types";

const apiMocks = vi.hoisted(() => ({
  listListingTasks: vi.fn(),
  getListingTask: vi.fn(),
  createListingTask: vi.fn(),
  saveListingDraft: vi.fn(),
  submitListingReview: vi.fn(),
  listExecutions: vi.fn(),
  getAuthSession: vi.fn(),
  logoutSession: vi.fn(),
  getReviewMetrics: vi.fn(),
  listListingVersions: vi.fn(),
  getListingVersion: vi.fn(),
  getMyWork: vi.fn(),
  changeOwnPassword: vi.fn(),
  assignListingTask: vi.fn(),
  updateListingPlan: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, ...apiMocks };
});

import App from "../App";

const SUMMARY: ListingTaskSummary = {
  id: "task-1",
  sku: "BTL-500-BLK",
  product_name: "Insulated Bottle",
  target_marketplace: "amazon_us",
  data_source: "constructed_sample",
  trial_cohort: null,
  assigned_reviewer_id: null,
  assigned_reviewer_name: null,
  assigned_at: null,
  status: "needs_review",
  priority: "normal",
  due_at: null,
  is_overdue: false,
  generator_model: "deepseek-flash",
  current_version: 1,
  missing_fields: ["package_contents"],
  risk_finding_count: 0,
  reviewer_name: null,
  reviewed_at: null,
  created_at: "2026-12-29T12:00:00+00:00",
  updated_at: "2026-12-29T12:00:00+00:00",
};

const DETAIL: ListingTaskDetail = {
  ...SUMMARY,
  assigned_by: null,
  approved_version: null,
  source: {
    sku: SUMMARY.sku,
    product_name: SUMMARY.product_name,
    source_text: "品牌: ExampleBrand\n材质: 304 stainless steel",
    target_marketplace: "amazon_us",
    data_source: "constructed_sample",
    trial_cohort: null,
  },
  facts: [
    { field: "brand", value: "ExampleBrand", evidence: "品牌: ExampleBrand" },
    { field: "material", value: "304 stainless steel", evidence: "材质: 304 stainless steel" },
  ],
  draft: {
    title: { text: "ExampleBrand Insulated Bottle", source_fields: ["brand"] },
    key_points: [{ text: "Made with 304 stainless steel.", source_fields: ["material"] }],
    description: { text: "An insulated bottle.", source_fields: ["brand", "material"] },
    search_terms: ["insulated bottle"],
    attributes: [{ name: "brand", value: "ExampleBrand", source_fields: ["brand"] }],
  },
  review: {
    missing_fields: ["package_contents"],
    risk_findings: [],
    requires_human_review: true,
  },
  original_draft: {
    title: { text: "ExampleBrand Insulated Bottle", source_fields: ["brand"] },
    key_points: [{ text: "Made with 304 stainless steel.", source_fields: ["material"] }],
    description: { text: "An insulated bottle.", source_fields: ["brand", "material"] },
    search_terms: ["insulated bottle"],
    attributes: [],
  },
  original_review: {
    missing_fields: ["package_contents"],
    risk_findings: [],
    requires_human_review: true,
  },
  reviewer_name: null,
  reviewed_at: null,
  review_comment: null,
  history: [
    {
      id: 1,
      event_type: "created",
      actor: "deepseek-flash",
      version: 1,
      occurred_at: "2026-12-29T12:00:00+00:00",
      comment: null,
      changed_fields: [],
    },
  ],
};

beforeEach(() => {
  apiMocks.getAuthSession.mockResolvedValue({
    user: {
      id: "user-1",
      username: "reviewer1",
      display_name: "审核一号",
      role: "reviewer",
      active: true,
      created_at: "2026-12-30T08:00:00+00:00",
    },
    csrf_token: "csrf-test-token",
    expires_at: "2026-12-31T08:00:00+00:00",
  });
  apiMocks.logoutSession.mockResolvedValue(undefined);
  apiMocks.listListingTasks.mockResolvedValue({ items: [SUMMARY], total: 1, limit: 20, offset: 0 });
  apiMocks.getListingTask.mockResolvedValue(DETAIL);
  apiMocks.listListingVersions.mockResolvedValue({
    task_id: "task-1", current_version: 1, approved_version: null,
    versions: [{ version: 1, author_type: "ai", author_name: "deepseek-flash", created_at: DETAIL.created_at, events: DETAIL.history }],
  });
  apiMocks.getListingVersion.mockResolvedValue({
    task_id: "task-1", version: 1, author_type: "ai", author_name: "deepseek-flash",
    created_at: DETAIL.created_at, facts: DETAIL.facts, draft: DETAIL.draft, review: DETAIL.review,
  });
  apiMocks.listExecutions.mockResolvedValue({ items: [], total: 0, limit: 100, offset: 0 });
  apiMocks.getReviewMetrics.mockResolvedValue({
    generated_at: "2026-12-30T08:00:00+00:00", scope: "real_trial",
    recorded_tasks_by_source: {
      total: 0, real_trial: 0, constructed_sample: 0, test: 0, legacy_unclassified: 0,
    },
    total_tasks: 0, pending_tasks: 0,
    approved_tasks: 0, returned_tasks: 0, closed_tasks: 0, average_cycle_seconds: null,
    human_edited_tasks: 0, human_edited_task_rate: 0, human_versions: 0,
    average_human_saves_per_task: 0, draft_edit_events: 0,
    average_changed_fields_per_edit: null, tasks_with_risk_findings: 0,
    tasks_with_missing_fields: 0, issue_classifications: 0, confirmed_issues: 0,
    false_positive_issues: 0, false_positive_rate: null, missed_issue_reports: 0,
    tasks_with_missed_issues: 0,
  });
  apiMocks.getMyWork.mockResolvedValue({ assigned_tasks: [], unresolved_mentions: [], unassigned_pending_tasks: 0, overdue_tasks: 0, urgent_tasks: 0 });
  apiMocks.changeOwnPassword.mockResolvedValue({ message: "密码已修改, 请使用新密码重新登录" });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("运营审核工作台根组件", () => {
  it("启动后加载待审核队列并自动打开第一条任务详情", async () => {
    render(<App />);

    expect(await screen.findByRole("heading", { name: "运营总览" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "审核工作台" }));
    expect(await screen.findByRole("heading", { name: "Insulated Bottle" })).toBeInTheDocument();
    expect(await screen.findByText("品牌: ExampleBrand")).toBeInTheDocument();
    expect(screen.getByLabelText("商品标题")).toHaveValue("ExampleBrand Insulated Bottle");
    await waitFor(() => {
      expect(apiMocks.listListingTasks).toHaveBeenCalledWith(
        "needs_review",
        expect.objectContaining({ limit: 20, offset: 0, sort: "updated_desc" }),
      );
      expect(apiMocks.getListingTask).toHaveBeenCalledWith("task-1");
    });
  });

  it("后端不可用时在队列区域显示中文错误", async () => {
    apiMocks.listListingTasks.mockRejectedValue(new Error("无法连接后端服务"));

    render(<App />);

    expect(await screen.findByText("无法连接后端服务")).toBeInTheDocument();
  });

  it("在任务详情保存优先级后刷新当前任务计划", async () => {
    apiMocks.updateListingPlan.mockResolvedValueOnce({
      ...DETAIL,
      priority: "urgent",
      history: [
        ...DETAIL.history,
        {
          id: 2,
          event_type: "plan_updated",
          actor: "审核一号 (reviewer1)",
          version: 1,
          occurred_at: "2026-12-31T08:00:00+00:00",
          comment: "优先级: 普通 → 紧急",
          changed_fields: [],
          old_priority: "normal",
          new_priority: "urgent",
          old_due_at: null,
          new_due_at: null,
        },
      ],
    });

    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "审核工作台" }));
    await screen.findByRole("heading", { name: "Insulated Bottle" });
    fireEvent.change(screen.getByLabelText("任务优先级"), { target: { value: "urgent" } });
    fireEvent.click(screen.getByRole("button", { name: "保存计划" }));

    await waitFor(() => {
      expect(apiMocks.updateListingPlan).toHaveBeenCalledWith("task-1", { priority: "urgent" });
    });
    expect(await screen.findByText("任务计划已保存，审核状态和草稿版本保持不变。")).toBeInTheDocument();
  });

  it("个人工作台展示逾期与紧急数量并突出逾期任务", async () => {
    apiMocks.getMyWork.mockResolvedValueOnce({
      assigned_tasks: [
        {
          task_id: "task-1",
          sku: "BTL-500-BLK",
          product_name: "Insulated Bottle",
          status: "needs_review",
          priority: "urgent",
          due_at: "2026-12-30T08:00:00+00:00",
          is_overdue: true,
          current_version: 1,
          updated_at: "2026-12-30T07:00:00+00:00",
        },
      ],
      unresolved_mentions: [],
      unassigned_pending_tasks: 0,
      overdue_tasks: 1,
      urgent_tasks: 1,
    });

    render(<App />);

    expect(await screen.findByText("逾期 1")).toBeInTheDocument();
    expect(screen.getByText("紧急 1")).toBeInTheDocument();
    expect(screen.getByText(/已逾期 ·/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /BTL-500-BLK · Insulated Bottle/ })).toHaveClass("overdue");
  });

  it("登录后修改密码成功会退出工作台并在登录页展示明确结果", async () => {
    render(<App />);
    await screen.findByRole("heading", { name: "运营总览" });
    fireEvent.click(screen.getByRole("button", { name: "修改密码" }));
    fireEvent.change(screen.getByLabelText("当前密码"), { target: { value: "current-password-123" } });
    fireEvent.change(screen.getByLabelText("新密码"), { target: { value: "new-password-123" } });
    fireEvent.change(screen.getByLabelText("确认新密码"), { target: { value: "new-password-123" } });
    fireEvent.click(screen.getByRole("button", { name: "确认修改密码" }));

    await waitFor(() => expect(apiMocks.changeOwnPassword).toHaveBeenCalledWith(
      "current-password-123",
      "new-password-123",
    ));
    expect(await screen.findByRole("heading", { name: "登录运营工作台" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("密码已修改, 请使用新密码重新登录");
  });
});
