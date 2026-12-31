// 规则反馈中心测试: 覆盖集中查看、管理员处置、角色只读、筛选和失败保留理由.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { RuleFeedbackItem, RuleFeedbackListResponse } from "../types";

const apiMocks = vi.hoisted(() => ({
  listRuleFeedback: vi.fn(),
  triageRuleFeedback: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, ...apiMocks };
});

import RuleFeedbackCenter from "../components/RuleFeedbackCenter";

const OPEN_ITEM: RuleFeedbackItem = {
  feedback_kind: "issue_accuracy",
  feedback_id: 17,
  task_id: "task-feedback-1",
  sku: "BTL-FEEDBACK-01",
  product_name: "保温杯",
  data_source: "constructed_sample",
  trial_cohort: null,
  version: 2,
  submitted_by: "审核一号 (reviewer1)",
  submitted_at: "2026-12-31T10:00:00+00:00",
  issue_id: "risk:material_safety_claim:title:0",
  classification: "false_positive",
  category: null,
  section: null,
  excerpt: null,
  note: "该表达只是材质规格，不构成食品接触安全承诺",
  latest_disposition: null,
};

const OPEN_RESULT: RuleFeedbackListResponse = {
  items: [OPEN_ITEM],
  total: 1,
  open_count: 1,
  triaged_count: 0,
  limit: 20,
  offset: 0,
};

beforeEach(() => {
  apiMocks.listRuleFeedback.mockResolvedValue(OPEN_RESULT);
  apiMocks.triageRuleFeedback.mockResolvedValue({
    ...OPEN_ITEM,
    latest_disposition: {
      id: 1,
      feedback_kind: "issue_accuracy",
      feedback_id: 17,
      task_version: 2,
      decision: "accepted",
      note: "纳入误报回归样例",
      actor: "平台管理员 (admin)",
      recorded_at: "2026-12-31T10:10:00+00:00",
    },
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("规则反馈处置中心", () => {
  it("管理员填写理由后纳入规则评估, 再刷新待处置队列", async () => {
    apiMocks.listRuleFeedback.mockResolvedValueOnce(OPEN_RESULT).mockResolvedValueOnce({
      ...OPEN_RESULT,
      items: [],
      total: 0,
      open_count: 0,
      triaged_count: 1,
    });
    render(<RuleFeedbackCenter canTriage onOpenTask={vi.fn()} />);

    expect(await screen.findByText(/BTL-FEEDBACK-01/)).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "纳入规则评估" });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/处置理由/), {
      target: { value: "纳入误报回归样例并补充适用范围" },
    });
    fireEvent.click(button);

    await waitFor(() => {
      expect(apiMocks.triageRuleFeedback).toHaveBeenCalledWith(
        "issue_accuracy",
        17,
        "accepted",
        "纳入误报回归样例并补充适用范围",
      );
    });
    expect(await screen.findByText(/本次处置不会自动修改规则/)).toBeInTheDocument();
    expect(apiMocks.listRuleFeedback).toHaveBeenCalledTimes(2);
  });

  it("审核等只读角色可查看线索和来源任务, 但看不到处置按钮", async () => {
    const onOpenTask = vi.fn();
    render(<RuleFeedbackCenter canTriage={false} onOpenTask={onOpenTask} />);

    expect(await screen.findByText("规则误报")).toBeInTheDocument();
    expect(screen.getByText(/仅管理员可记录处置结论/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "纳入规则评估" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "查看来源任务" }));
    expect(onOpenTask).toHaveBeenCalledWith("task-feedback-1");
  });

  it("筛选已处置线索时显示管理员决定和完整理由", async () => {
    apiMocks.listRuleFeedback.mockImplementation(async (status: string) =>
      status === "triaged"
        ? {
            items: [
              {
                ...OPEN_ITEM,
                feedback_kind: "missed_issue",
                classification: null,
                category: "risk_claim",
                section: "description",
                excerpt: "waterproof forever",
                latest_disposition: {
                  id: 2,
                  feedback_kind: "missed_issue",
                  feedback_id: 17,
                  task_version: 2,
                  decision: "rejected",
                  note: "缺少平台要求和可复现证据，暂不形成规则",
                  actor: "平台管理员 (admin)",
                  recorded_at: "2026-12-31T10:20:00+00:00",
                },
              },
            ],
            total: 1,
            open_count: 0,
            triaged_count: 1,
            limit: 20,
            offset: 0,
          }
        : OPEN_RESULT,
    );
    render(<RuleFeedbackCenter canTriage={false} onOpenTask={vi.fn()} />);
    await screen.findByText("规则误报");

    fireEvent.click(screen.getByRole("tab", { name: "已处置" }));

    expect(await screen.findByText("不纳入规则调整")).toBeInTheDocument();
    expect(screen.getByText(/缺少平台要求和可复现证据/)).toBeInTheDocument();
    expect(apiMocks.listRuleFeedback).toHaveBeenLastCalledWith("triaged", 20, 0);
  });

  it("处置失败时保留管理员输入并显示可重试错误", async () => {
    apiMocks.triageRuleFeedback.mockRejectedValueOnce(new Error("网络暂时不可用"));
    render(<RuleFeedbackCenter canTriage onOpenTask={vi.fn()} />);
    await screen.findByText(/BTL-FEEDBACK-01/);
    const textarea = screen.getByLabelText(/处置理由/);
    fireEvent.change(textarea, { target: { value: "等待补充证据后再判断" } });
    fireEvent.click(screen.getByRole("button", { name: "不纳入调整" }));

    expect(await screen.findByText(/处置理由已保留/)).toBeInTheDocument();
    expect(textarea).toHaveValue("等待补充证据后再判断");
  });
});
