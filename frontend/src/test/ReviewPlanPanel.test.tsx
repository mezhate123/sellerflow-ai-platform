// 任务计划面板测试: 验证优先级、截止时间、UTC 转换、取消截止与状态限制.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ReviewPlanPanel from "../components/ReviewPlanPanel";
import type { ListingTaskDetail } from "../types";

afterEach(cleanup);

const DETAIL = {
  id: "task-plan-1",
  status: "needs_review",
  priority: "normal",
  due_at: null,
  is_overdue: false,
} as ListingTaskDetail;

describe("任务优先级与截止时间面板", () => {
  it("把浏览器本地输入转换为 UTC ISO 并提交优先级变化", async () => {
    const onUpdatePlan = vi.fn(async () => true);
    render(<ReviewPlanPanel detail={DETAIL} busy={false} onUpdatePlan={onUpdatePlan} />);

    fireEvent.change(screen.getByLabelText("任务优先级"), { target: { value: "urgent" } });
    fireEvent.change(screen.getByLabelText("截止时间"), { target: { value: "2030-01-02T03:04" } });
    fireEvent.click(screen.getByRole("button", { name: "保存计划" }));

    await waitFor(() => {
      expect(onUpdatePlan).toHaveBeenCalledWith({
        priority: "urgent",
        due_at: new Date("2030-01-02T03:04").toISOString(),
      });
    });
  });

  it("已设置截止时间时可以显式取消且不修改优先级", async () => {
    const onUpdatePlan = vi.fn(async () => true);
    render(
      <ReviewPlanPanel
        detail={{ ...DETAIL, status: "returned", priority: "high", due_at: "2030-01-02T00:00:00Z" }}
        busy={false}
        onUpdatePlan={onUpdatePlan}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "取消截止时间" }));

    await waitFor(() => expect(onUpdatePlan).toHaveBeenCalledWith({ due_at: null }));
    expect(screen.getByLabelText("任务优先级")).toBeEnabled();
  });

  it("已批准定稿锁定计划并说明不再计算逾期 SLA", () => {
    render(
      <ReviewPlanPanel
        detail={{ ...DETAIL, status: "approved", due_at: "2029-01-01T00:00:00Z" }}
        busy={false}
        onUpdatePlan={vi.fn(async () => true)}
      />,
    );

    expect(screen.queryByLabelText("任务优先级")).not.toBeInTheDocument();
    expect(screen.getByText(/已批准定稿不能修改优先级和截止时间/)).toBeInTheDocument();
    expect(screen.getByText(/定稿 · 截止/)).toBeInTheDocument();
  });

  it("保存失败时保留输入并显示可修正错误", async () => {
    const onUpdatePlan = vi.fn(async () => false);
    render(<ReviewPlanPanel detail={DETAIL} busy={false} onUpdatePlan={onUpdatePlan} />);

    fireEvent.change(screen.getByLabelText("任务优先级"), { target: { value: "low" } });
    fireEvent.click(screen.getByRole("button", { name: "保存计划" }));

    expect(await screen.findByText(/任务计划保存失败/)).toBeInTheDocument();
    expect(screen.getByLabelText("任务优先级")).toHaveValue("low");
    expect(screen.getByRole("button", { name: "保存计划" })).toBeEnabled();
  });
});
