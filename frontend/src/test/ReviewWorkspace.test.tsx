// 审核工作区组件测试: 验证三栏关键信息、按钮状态和编辑回调.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ReviewWorkspace from "../components/ReviewWorkspace";
import type { ListingTaskDetail } from "../types";

afterEach(cleanup);

const DETAIL: ListingTaskDetail = {
  id: "12345678-abcd-4321-abcd-1234567890ab",
  sku: "BTL-500-BLK",
  product_name: "Insulated Bottle",
  target_marketplace: "amazon_us",
  status: "needs_review",
  generator_model: "deepseek-flash",
  current_version: 1,
  approved_version: null,
  source: {
    sku: "BTL-500-BLK",
    product_name: "Insulated Bottle",
    source_text: "品牌: ExampleBrand\n材质: 304 stainless steel",
    target_marketplace: "amazon_us",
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
});
