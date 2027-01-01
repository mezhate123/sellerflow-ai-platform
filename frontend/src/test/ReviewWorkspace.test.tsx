// 审核工作区组件测试: 验证三栏关键信息、按钮状态和编辑回调.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ReviewWorkspace from "../components/ReviewWorkspace";
import type { ListingTaskDetail } from "../types";

// 版本数据加载由独立组件测试覆盖, 工作区测试只验证面板已挂载.
vi.mock("../components/VersionHistoryPanel", () => ({
  default: () => <div aria-label="修订版本时间线测试占位" />,
}));

afterEach(cleanup);

const DETAIL: ListingTaskDetail = {
  id: "12345678-abcd-4321-abcd-1234567890ab",
  sku: "BTL-500-BLK",
  product_name: "Insulated Bottle",
  target_marketplace: "amazon_us",
  data_source: "constructed_sample",
  trial_cohort: null,
  assigned_reviewer_id: null,
  assigned_reviewer_name: null,
  assigned_at: null,
  assigned_by: null,
  status: "needs_review",
  priority: "normal",
  due_at: null,
  is_overdue: false,
  generator_model: "deepseek-flash",
  current_version: 1,
  approved_version: null,
  source: {
    sku: "BTL-500-BLK",
    product_name: "Insulated Bottle",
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
    search_terms: ["insulated bottle", "500ml bottle"],
    attributes: [{ name: "brand", value: "ExampleBrand", source_fields: ["brand"] }],
  },
  review: {
    missing_fields: ["package_contents"],
    risk_findings: [
      {
        code: "absolute_superlative",
        phrase: "Best",
        section: "title",
        message: "含有绝对化或排名类用语, 需要人工确认依据和平台规则。",
      },
    ],
    requires_human_review: true,
  },
  original_draft: {
    title: { text: "ExampleBrand Insulated Bottle", source_fields: ["brand"] },
    key_points: [{ text: "Made with 304 stainless steel.", source_fields: ["material"] }],
    description: { text: "An insulated bottle.", source_fields: ["brand", "material"] },
    search_terms: ["insulated bottle"],
    attributes: [],
  },
  original_review: { missing_fields: ["package_contents"], risk_findings: [], requires_human_review: true },
  reviewer_name: null,
  reviewed_at: null,
  review_comment: null,
  created_at: "2026-12-29T12:00:00+00:00",
  updated_at: "2026-12-29T12:00:00+00:00",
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

function renderWorkspace(overrides: Partial<React.ComponentProps<typeof ReviewWorkspace>> = {}) {
  const props: React.ComponentProps<typeof ReviewWorkspace> = {
    detail: DETAIL,
    draft: DETAIL.draft,
    searchTermsText: "insulated bottle, 500ml bottle",
    operator: "本地运营",
    currentUser: { id: "user-1", username: "operator", display_name: "本地运营", role: "reviewer", active: true, created_at: "2026-12-30T00:00:00+00:00" },
    comment: "",
    busy: null,
    dirty: false,
    actionError: null,
    onDraftChange: vi.fn(),
    onSearchTermsTextChange: vi.fn(),
    onOperatorChange: vi.fn(),
    onCommentChange: vi.fn(),
    onSave: vi.fn(),
    onApprove: vi.fn(),
    onReturn: vi.fn(),
    onReopen: vi.fn(),
    onExport: vi.fn(),
    onRestoreVersion: vi.fn(async () => true),
    onAssign: vi.fn(async () => true),
    onUpdatePlan: vi.fn(async () => true),
    onAddComment: vi.fn(async () => true),
    onResolveComment: vi.fn(async () => true),
    onCreateRevision: vi.fn(async () => true),
    onCreateSourceRevision: vi.fn(async () => true),
    onOpenTask: vi.fn(),
    onResolveIssue: vi.fn(),
    onClassifyIssue: vi.fn(async () => true),
    onReportMissedIssue: vi.fn(async () => true),
  };
  return { props, merged: { ...props, ...overrides }, ...render(<ReviewWorkspace {...props} {...overrides} />) };
}

describe("运营审核工作区", () => {
  it("同时展示原文依据、可编辑草稿和检查报告", () => {
    renderWorkspace();

    expect(screen.getByRole("heading", { name: "原始资料与事实依据" })).toBeInTheDocument();
    expect(screen.getByText("品牌: ExampleBrand")).toBeInTheDocument();
    expect(screen.getByLabelText("商品标题")).toHaveValue("ExampleBrand Insulated Bottle");
    expect(screen.getByText("包装清单")).toBeInTheDocument();
    expect(screen.getByText("Best")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "通过并形成内部定稿" })).toBeEnabled();
  });

  it("阻断问题未处理时禁止通过, 填写理由后提交处理结论", () => {
    const onResolveIssue = vi.fn();
    const issue = {
      id: "risk:health_or_safety_claim:title:1", category: "risk_claim" as const,
      rule_code: "health_or_safety_claim", severity: "blocking" as const,
      section: "title", excerpt: "FDA approved", message: "含有医疗宣称",
      suggestion: "补充认证依据或删除宣称",
    };
    const detail = {
      ...DETAIL,
      review: { ...DETAIL.review, issues: [issue] },
      issue_resolutions: [],
    };
    renderWorkspace({ detail, onResolveIssue });

    expect(screen.getByRole("button", { name: "通过并形成内部定稿" })).toBeDisabled();
    expect(screen.getByText(/仍有 1 条阻断问题/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("处理理由（至少 2 个字符）"), { target: { value: "已取得合规确认" } });
    fireEvent.click(screen.getByRole("button", { name: "保存处理结论" }));
    expect(onResolveIssue).toHaveBeenCalledWith("risk:health_or_safety_claim:title:1", "accepted_risk", "已取得合规确认");
  });

  it("退回任务填写原因后可以重新打开修订", () => {
    const onReopen = vi.fn();
    const returned: ListingTaskDetail = {
      ...DETAIL,
      status: "returned",
      reviewer_name: "主管李",
      reviewed_at: "2026-12-30T10:00:00+00:00",
      review_comment: "缺少包装清单, 请补充后修订",
    };
    const { merged, rerender } = renderWorkspace({ detail: returned, onReopen });

    expect(screen.getByText("已退回修改")).toBeInTheDocument();
    expect(screen.getByText("退回原因：缺少包装清单, 请补充后修订")).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "重新打开修订" });
    expect(button).toBeDisabled();
    rerender(
      <ReviewWorkspace {...merged} comment="供应商已补充包装清单, 重新修订" />,
    );
    const readyButton = screen.getByRole("button", { name: "重新打开修订" });
    expect(readyButton).toBeEnabled();
    fireEvent.click(readyButton);

    expect(onReopen).toHaveBeenCalledOnce();
  });

  it("已批准定稿提供 JSON 和 CSV 交接下载", () => {
    const onExport = vi.fn();
    const approved: ListingTaskDetail = {
      ...DETAIL,
      status: "approved",
      approved_version: 1,
      reviewer_name: "主管李",
      reviewed_at: "2026-12-30T10:00:00+00:00",
      review_comment: "核对完成",
    };
    renderWorkspace({ detail: approved, onExport });

    expect(screen.getByText(/内部定稿版本 v1/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "下载 JSON" }));
    fireEvent.click(screen.getByRole("button", { name: "下载 CSV" }));
    expect(onExport).toHaveBeenNthCalledWith(1, "json");
    expect(onExport).toHaveBeenNthCalledWith(2, "csv");
  });

  it("展示最新规则反馈并把新判断作为不可覆盖记录提交", async () => {
    const onClassifyIssue = vi.fn(async () => true);
    const issue = {
      id: "missing:package_contents",
      category: "missing_field" as const,
      rule_code: "required_field",
      severity: "warning" as const,
      section: "facts",
      excerpt: null,
      message: "缺少商品事实字段 package_contents",
      suggestion: "补充包装清单",
    };
    const detail: ListingTaskDetail = {
      ...DETAIL,
      review: { ...DETAIL.review, issues: [issue] },
      issue_accuracy_feedback: [
        { id: 1, issue_id: issue.id, version: 1, classification: "false_positive", note: "初次判断", actor: "运营甲", recorded_at: "2026-12-30T08:00:00+00:00" },
        { id: 2, issue_id: issue.id, version: 1, classification: "confirmed", note: "回看后确认", actor: "运营乙", recorded_at: "2026-12-30T09:00:00+00:00" },
      ],
    };

    renderWorkspace({ detail, onClassifyIssue });

    expect(screen.getByText(/已确认是有效问题/)).toBeInTheDocument();
    expect(screen.getByText(/运营乙/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("判断说明（至少 2 个字符）"), { target: { value: "该缺失不影响当前平台必填项" } });
    fireEvent.click(screen.getByRole("button", { name: "标记误报" }));
    await waitFor(() => expect(onClassifyIssue).toHaveBeenCalledWith(issue.id, "false_positive", "该缺失不影响当前平台必填项"));
  });

  it("允许运营记录位置和原文明确的疑似漏报", async () => {
    const onReportMissedIssue = vi.fn(async () => true);
    renderWorkspace({ onReportMissedIssue });

    fireEvent.change(screen.getByLabelText("问题类别"), { target: { value: "risk_claim" } });
    fireEvent.change(screen.getByLabelText("所在位置"), { target: { value: "attributes" } });
    fireEvent.change(screen.getByLabelText("被漏掉的原文片段（有则填写）"), { target: { value: "food-grade material" } });
    fireEvent.change(screen.getByLabelText("漏报说明（至少 2 个字符）"), { target: { value: "供应商只有口头声明却写成属性" } });
    fireEvent.click(screen.getByRole("button", { name: "保存疑似漏报" }));

    await waitFor(() => expect(onReportMissedIssue).toHaveBeenCalledWith({
      category: "risk_claim",
      section: "attributes",
      excerpt: "food-grade material",
      note: "供应商只有口头声明却写成属性",
    }));
  });

  it("修改标题时保留事实引用并通知父组件", () => {
    const onDraftChange = vi.fn();
    renderWorkspace({ onDraftChange });

    fireEvent.change(screen.getByLabelText("商品标题"), { target: { value: "Updated title" } });

    expect(onDraftChange).toHaveBeenCalledWith({
      ...DETAIL.draft,
      title: { ...DETAIL.draft.title, text: "Updated title" },
    });
  });

  it("存在未保存修改时禁用审核结论按钮并提示先保存", () => {
    renderWorkspace({ dirty: true });

    expect(screen.getByText("有未保存修改")).toBeInTheDocument();
    expect(screen.getByText("草稿有未保存修改，请先保存再提交审核结论。")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "保存修改" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "退回修改" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "通过并形成内部定稿" })).toBeDisabled();
  });

  it("提交更新后的商品资料派生任务, 生成期间禁用按钮防止重复点击", async () => {
    let resolveCreate: (value: boolean) => void = () => undefined;
    const onCreateSourceRevision = vi.fn(
      () =>
        new Promise<boolean>((resolve) => {
          resolveCreate = resolve;
        }),
    );
    renderWorkspace({ onCreateSourceRevision });

    fireEvent.click(screen.getByRole("button", { name: "用更新商品资料派生任务" }));
    expect(screen.getByLabelText("派生任务商品名称")).toHaveValue("Insulated Bottle");
    expect(screen.getByLabelText("派生任务商品原文")).toHaveValue(
      "品牌: ExampleBrand\n材质: 304 stainless steel",
    );
    expect(screen.getByRole("button", { name: "创建派生任务" })).toBeDisabled();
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

    expect(screen.getByRole("button", { name: "生成中…" })).toBeDisabled();
    expect(onCreateSourceRevision).toHaveBeenCalledWith({
      reason: "供应商补充容量资料",
      productName: "Insulated Bottle Pro",
      sourceText: "品牌: ExampleBrand\n材质: 304 stainless steel\n容量: 750ml",
      newSku: "BTL-750-BLK",
    });
    resolveCreate(true);
    await waitFor(() => expect(screen.getByRole("button", { name: "创建派生任务" })).toBeEnabled());
    expect(onCreateSourceRevision).toHaveBeenCalledTimes(1);
  });

  it("资料派生失败时显示错误并保留已填内容供修正", async () => {
    const onCreateSourceRevision = vi.fn(async () => false);
    renderWorkspace({ onCreateSourceRevision });

    fireEvent.click(screen.getByRole("button", { name: "用更新商品资料派生任务" }));
    fireEvent.change(screen.getByLabelText("派生任务商品名称"), {
      target: { value: "Insulated Bottle Pro" },
    });
    fireEvent.change(screen.getByLabelText("派生任务更新原因"), {
      target: { value: "供应商补充容量资料" },
    });
    fireEvent.click(screen.getByRole("button", { name: "创建派生任务" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("派生任务创建失败");
    expect(screen.getByLabelText("派生任务商品名称")).toHaveValue("Insulated Bottle Pro");
    expect(screen.getByLabelText("派生任务更新原因")).toHaveValue("供应商补充容量资料");
  });

  it("派生任务详情展示来源谱系并支持跳回来源任务", () => {
    const onOpenTask = vi.fn();
    const derived: ListingTaskDetail = {
      ...DETAIL,
      history: [
        {
          ...DETAIL.history[0],
          comment: "供应商补充容量资料",
          revision_of_task_id: "abcdef12-3456-7890-abcd-ef1234567890",
          revision_of_version: 2,
          revision_kind: "source_update",
        },
      ],
    };
    renderWorkspace({ detail: derived, onOpenTask });

    expect(screen.getByText("商品资料更新派生任务")).toBeInTheDocument();
    expect(screen.getByText(/派生自任务 ABCDEF12 第 v2 版/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "查看来源任务" }));
    expect(onOpenTask).toHaveBeenCalledWith("abcdef12-3456-7890-abcd-ef1234567890");
  });
});
