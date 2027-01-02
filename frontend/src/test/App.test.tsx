// 根组件集成测试: 使用模拟 API 验证队列加载、详情联动和错误提示.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  getReviewSavedViewsStorageKey,
  REVIEW_SAVED_VIEWS_VERSION,
  type SavedReviewView,
} from "../reviewSavedViews";
import type { ListingTaskDetail, ListingTaskSummary } from "../types";

const apiMocks = vi.hoisted(() => ({
  listListingTasks: vi.fn(),
  getListingTask: vi.fn(),
  createListingTask: vi.fn(),
  saveListingDraft: vi.fn(),
  submitListingReview: vi.fn(),
  listExecutions: vi.fn(),
  getInventoryHealth: vi.fn(),
  getAuthSession: vi.fn(),
  logoutSession: vi.fn(),
  getReviewMetrics: vi.fn(),
  getReviewQualityTrends: vi.fn(),
  listReviewSlaNotifications: vi.fn(),
  listListingVersions: vi.fn(),
  getListingVersion: vi.fn(),
  getMyWork: vi.fn(),
  changeOwnPassword: vi.fn(),
  listActiveSessions: vi.fn(),
  revokeActiveSession: vi.fn(),
  revokeOtherActiveSessions: vi.fn(),
  assignListingTask: vi.fn(),
  updateListingPlan: vi.fn(),
  createListingSourceRevision: vi.fn(),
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

const SAVED_VIEW: SavedReviewView = {
  id: "saved-view-1",
  name: "高优逾期",
  controls: {
    q: "Bottle",
    dataSource: "test",
    risk: "yes",
    missing: "no",
    sort: "priority_desc",
    assignment: "mine",
    priority: "urgent",
    overdue: "overdue",
  },
};

/** 按当前本地数据版本写入测试视图, 模拟同一用户刷新前已有的浏览器数据. */
function seedSavedViews(userId: string, views: SavedReviewView[]): void {
  window.localStorage.setItem(
    getReviewSavedViewsStorageKey(userId),
    JSON.stringify({ version: REVIEW_SAVED_VIEWS_VERSION, views }),
  );
}

beforeEach(() => {
  window.localStorage.clear();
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
  apiMocks.getInventoryHealth.mockResolvedValue({
    rule_enabled: true,
    threshold: 0,
    summary: {
      total_executions: 0,
      reported_inventory: 0,
      unreported_inventory: 0,
      zero_stock: 0,
      active_stock_total: 0,
      at_or_below_threshold: 0,
      inventory_rule_paused: 0,
      manual_paused: 0,
    },
    items: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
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
  apiMocks.getReviewQualityTrends.mockResolvedValue({
    generated_at: "2026-12-30T08:00:00+00:00",
    scope: "real_trial",
    bucket: "day",
    range_start: "2026-11-30T00:00:00Z",
    range_end: "2026-12-30T00:00:00Z",
    total_buckets: 0,
    limit: 30,
    offset: 0,
    has_samples: false,
    sample_status: "no_samples",
    items: [],
  });
  apiMocks.listReviewSlaNotifications.mockResolvedValue({
    items: [],
    total: 0,
    unread_count: 0,
    limit: 10,
    offset: 0,
  });
  apiMocks.getMyWork.mockResolvedValue({ assigned_tasks: [], unresolved_mentions: [], unassigned_pending_tasks: 0, overdue_tasks: 0, urgent_tasks: 0 });
  apiMocks.changeOwnPassword.mockResolvedValue({ message: "密码已修改, 请使用新密码重新登录" });
  apiMocks.listActiveSessions.mockResolvedValue([
    {
      session_id: "session-current",
      created_at: "2026-12-30T08:00:00+00:00",
      expires_at: "2026-12-31T08:00:00+00:00",
      is_current: true,
    },
  ]);
  apiMocks.revokeActiveSession.mockResolvedValue({ message: "登录会话已撤销", revoked_count: 1 });
  apiMocks.revokeOtherActiveSessions.mockResolvedValue({
    message: "已撤销其他全部活动会话",
    revoked_count: 0,
  });
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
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

  /** 验证顶部导航可进入独立审核洞察页, 且页面不展示会话令牌. */
  it("可从顶部导航进入审核洞察并加载趋势与个人提醒", async () => {
    render(<App />);
    await screen.findByRole("heading", { name: "运营总览" });

    fireEvent.click(screen.getByRole("button", { name: "审核洞察" }));

    expect(await screen.findByRole("heading", { name: "审核洞察" })).toBeInTheDocument();
    expect(await screen.findByText("当前查询范围没有可用样本")).toBeInTheDocument();
    expect(await screen.findByText("当前没有审核 SLA 提醒")).toBeInTheDocument();
    await waitFor(() => {
      expect(apiMocks.getReviewQualityTrends).toHaveBeenCalledWith(
        expect.objectContaining({
          scope: "real_trial",
          bucket: "day",
          limit: 30,
          offset: 0,
        }),
      );
      expect(apiMocks.listReviewSlaNotifications).toHaveBeenCalledWith({
        unread_only: false,
        limit: 10,
        offset: 0,
      });
    });
    expect(document.body.textContent).not.toContain("csrf-test-token");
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

  /** 验证顶部入口打开登录会话弹窗, 读取当前账号会话且不泄露内存中的 CSRF 令牌. */
  it("从顶部打开登录会话弹窗并读取当前账号的活动会话", async () => {
    render(<App />);
    await screen.findByRole("heading", { name: "运营总览" });

    fireEvent.click(screen.getByRole("button", { name: "登录会话" }));

    expect(await screen.findByRole("heading", { name: "登录会话" })).toBeInTheDocument();
    await waitFor(() => expect(apiMocks.listActiveSessions).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("当前会话")).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("csrf-test-token");

    fireEvent.click(screen.getByRole("button", { name: "关闭登录会话" }));
    expect(screen.queryByRole("heading", { name: "登录会话" })).toBeNull();
  });

  /** 验证应用视图完整恢复八项条件、保留独立状态页签, 并在手动修改后取消当前标记. */
  it("应用保存视图后恢复全部条件并显示当前视图", async () => {
    seedSavedViews("user-1", [SAVED_VIEW]);
    render(<App />);

    fireEvent.click(
      await screen.findByRole("button", { name: "审核工作台" }),
    );
    await screen.findByRole("heading", { name: "Insulated Bottle" });
    fireEvent.click(screen.getByRole("button", { name: "管理" }));
    fireEvent.click(
      screen.getByRole("button", { name: "应用视图 高优逾期" }),
    );

    await waitFor(() => {
      expect(apiMocks.listListingTasks).toHaveBeenCalledWith(
        "needs_review",
        {
          limit: 20,
          offset: 0,
          sort: "priority_desc",
          q: "Bottle",
          data_source: "test",
          has_risk: true,
          has_missing_fields: false,
          assignment: "mine",
          priority: "urgent",
          overdue: true,
        },
      );
    });
    expect(screen.getByText(/当前视图：/)).toHaveTextContent(
      "当前视图：高优逾期",
    );
    expect(screen.getByRole("tab", { name: "待审核" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByLabelText("搜索 SKU 或商品名称")).toHaveValue("Bottle");
    expect(screen.getByLabelText("资料真实来源")).toHaveValue("test");
    expect(screen.getByLabelText("风险文案")).toHaveValue("yes");
    expect(screen.getByLabelText("缺失字段")).toHaveValue("no");
    expect(screen.getByLabelText("负责人")).toHaveValue("mine");
    expect(
      screen.getByRole("combobox", { name: "优先级" }),
    ).toHaveValue("urgent");
    expect(screen.getByLabelText("截止状态")).toHaveValue("overdue");
    expect(screen.getByLabelText("排序方式")).toHaveValue("priority_desc");

    fireEvent.change(screen.getByLabelText("风险文案"), {
      target: { value: "any" },
    });
    await waitFor(() => {
      expect(screen.queryByText(/当前视图：/)).not.toBeInTheDocument();
    });
  });

  /** 验证保存后的个人视图在工作台重新挂载时仍能从本地存储恢复. */
  it("保存视图后刷新工作台仍可恢复", async () => {
    const firstRender = render(<App />);

    fireEvent.click(
      await screen.findByRole("button", { name: "审核工作台" }),
    );
    await screen.findByRole("heading", { name: "Insulated Bottle" });
    fireEvent.change(screen.getByLabelText("资料真实来源"), {
      target: { value: "test" },
    });
    fireEvent.change(screen.getByLabelText("风险文案"), {
      target: { value: "yes" },
    });
    await waitFor(() => {
      expect(apiMocks.listListingTasks).toHaveBeenLastCalledWith(
        "needs_review",
        expect.objectContaining({
          data_source: "test",
          has_risk: true,
        }),
      );
    });
    fireEvent.click(screen.getByRole("button", { name: "管理" }));
    fireEvent.change(screen.getByLabelText("视图名称"), {
      target: { value: "风险商品" },
    });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "保存" })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));

    expect(screen.getByText(/当前视图：/)).toHaveTextContent(
      "当前视图：风险商品",
    );
    const stored = window.localStorage.getItem(
      getReviewSavedViewsStorageKey("user-1"),
    );
    expect(stored).toContain('"name":"风险商品"');

    firstRender.unmount();
    render(<App />);
    fireEvent.click(
      await screen.findByRole("button", { name: "审核工作台" }),
    );
    await screen.findByRole("heading", { name: "Insulated Bottle" });
    fireEvent.click(screen.getByRole("button", { name: "管理" }));
    expect(
      screen.getByRole("button", { name: "应用视图 风险商品" }),
    ).toBeInTheDocument();
  });

  /** 验证当前视图重命名后标记同步更新, 删除后清除当前视图且不影响队列. */
  it("重命名当前视图后保留标记并在删除后清除", async () => {
    seedSavedViews("user-1", [SAVED_VIEW]);
    render(<App />);

    fireEvent.click(
      await screen.findByRole("button", { name: "审核工作台" }),
    );
    await screen.findByRole("heading", { name: "Insulated Bottle" });
    fireEvent.click(screen.getByRole("button", { name: "管理" }));
    fireEvent.click(
      screen.getByRole("button", { name: "应用视图 高优逾期" }),
    );
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "重命名视图 高优逾期" }),
      ).toBeEnabled();
    });

    fireEvent.click(
      screen.getByRole("button", { name: "重命名视图 高优逾期" }),
    );
    fireEvent.change(screen.getByLabelText("重命名视图 高优逾期"), {
      target: { value: "紧急待办" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存名称" }));
    expect(screen.getByText(/当前视图：/)).toHaveTextContent(
      "当前视图：紧急待办",
    );

    fireEvent.click(
      screen.getByRole("button", { name: "删除视图 紧急待办" }),
    );
    expect(screen.queryByText(/当前视图：/)).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "应用视图 紧急待办" }),
    ).not.toBeInTheDocument();
    expect(window.localStorage.getItem(
      getReviewSavedViewsStorageKey("user-1"),
    )).toBe(
      JSON.stringify({ version: REVIEW_SAVED_VIEWS_VERSION, views: [] }),
    );
  });

  /** 验证配额不足时给出中文错误, 且界面与本地数据中的已有视图保持完整. */
  it("配额不足时显示中文错误并保留已有视图", async () => {
    seedSavedViews("user-1", [SAVED_VIEW]);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("quota exceeded", "QuotaExceededError");
    });
    render(<App />);

    fireEvent.click(
      await screen.findByRole("button", { name: "审核工作台" }),
    );
    await screen.findByRole("heading", { name: "Insulated Bottle" });
    fireEvent.click(screen.getByRole("button", { name: "管理" }));
    fireEvent.change(screen.getByLabelText("视图名称"), {
      target: { value: "新视图" },
    });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "保存" })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));

    expect(
      await screen.findByText(
        "浏览器本地存储空间不足，无法保存视图，已有视图未受影响。",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "应用视图 高优逾期" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/当前视图：/)).not.toBeInTheDocument();
  });

  /** 验证更新商品资料会调用派生接口, 并按新任务刷新详情与提示. */
  it("用更新商品资料派生任务后打开新任务并显示来源谱系", async () => {
    const derived: ListingTaskDetail = {
      ...DETAIL,
      id: "task-2",
      sku: "BTL-750-BLK",
      product_name: "Insulated Bottle Pro",
      source: {
        ...DETAIL.source,
        sku: "BTL-750-BLK",
        product_name: "Insulated Bottle Pro",
        source_text: "品牌: ExampleBrand\n材质: 304 stainless steel\n容量: 750ml",
      },
      history: [
        {
          id: 2,
          event_type: "created",
          actor: "审核一号",
          version: 1,
          occurred_at: "2026-12-30T09:00:00+00:00",
          comment: "供应商补充容量资料",
          changed_fields: ["product_name", "source_text", "sku"],
          revision_of_task_id: "task-1",
          revision_of_version: 1,
          revision_kind: "source_update",
        },
      ],
    };
    apiMocks.listListingTasks.mockResolvedValue({
      items: [
        SUMMARY,
        {
          ...SUMMARY,
          id: "task-2",
          product_name: "Insulated Bottle Pro",
          sku: "BTL-750-BLK",
        },
      ],
      total: 2,
      limit: 20,
      offset: 0,
    });
    apiMocks.getListingTask.mockImplementation(async (taskId: string) =>
      taskId === "task-2" ? derived : DETAIL,
    );
    apiMocks.createListingSourceRevision.mockResolvedValue(derived);
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "审核工作台" }));
    await screen.findByRole("heading", { name: "Insulated Bottle" });
    fireEvent.click(screen.getByRole("button", { name: "用更新商品资料派生任务" }));
    fireEvent.change(screen.getByLabelText("派生任务商品名称"), {
      target: { value: "Insulated Bottle Pro" },
    });
    fireEvent.change(screen.getByLabelText("派生任务商品原文"), {
      target: { value: "品牌: ExampleBrand\n材质: 304 stainless steel\n容量: 750ml" },
    });
    fireEvent.change(screen.getByLabelText("派生任务新 SKU"), {
      target: { value: "BTL-750-BLK" },
    });
    fireEvent.change(screen.getByLabelText("派生任务更新原因"), {
      target: { value: "供应商补充容量资料" },
    });
    fireEvent.click(screen.getByRole("button", { name: "创建派生任务" }));

    expect(await screen.findByRole("heading", { name: "Insulated Bottle Pro" })).toBeInTheDocument();
    expect(apiMocks.createListingSourceRevision).toHaveBeenCalledWith("task-1", {
      reason: "供应商补充容量资料",
      product_name: "Insulated Bottle Pro",
      source_text: "品牌: ExampleBrand\n材质: 304 stainless steel\n容量: 750ml",
      new_sku: "BTL-750-BLK",
    });
    expect(await screen.findByText(/已用更新后的商品资料派生新任务 BTL-750-BLK/)).toBeInTheDocument();
  });
});
