// 审核队列侧栏测试: 验证组合筛选、搜索、清空条件与分页回调.
import { useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import QueueSidebar, {
  EMPTY_QUEUE_CONTROLS,
  type TaskQueueControls,
} from "../components/QueueSidebar";

afterEach(cleanup);

describe("审核队列组合筛选", () => {
  it("组合应用搜索、来源、风险、缺失和排序条件并支持清空", () => {
    const changes = vi.fn((_controls: TaskQueueControls) => undefined);

    /** 用父级状态模拟受控筛选条件, 让连续操作能累积. */
    function Harness() {
      const [controls, setControls] = useState<TaskQueueControls>(EMPTY_QUEUE_CONTROLS);
      return (
        <QueueSidebar
          filter="needs_review"
          tasks={[]}
          selectedId={null}
          loading={false}
          error={null}
          total={45}
          page={1}
          pageSize={20}
          controls={controls}
          currentUserId="user-1"
          selectedForExport={new Set()}
          exporting={false}
          exportError={null}
          onFilterChange={vi.fn()}
          onControlsChange={(next) => {
            changes(next);
            setControls(next);
          }}
          onPageChange={vi.fn()}
          onSelect={vi.fn()}
          onRefresh={vi.fn()}
          onNewTask={vi.fn()}
          onBatchImport={vi.fn()}
          onToggleExport={vi.fn()}
          onSelectPageForExport={vi.fn()}
          onBatchExport={vi.fn()}
        />
      );
    }

    render(<Harness />);
    fireEvent.change(screen.getByLabelText("搜索 SKU 或商品名称"), { target: { value: " Alpha Bottle " } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    fireEvent.change(screen.getByLabelText("资料真实来源"), { target: { value: "test" } });
    fireEvent.change(screen.getByLabelText("风险文案"), { target: { value: "yes" } });
    fireEvent.change(screen.getByLabelText("缺失字段"), { target: { value: "no" } });
    fireEvent.change(screen.getByLabelText("优先级"), { target: { value: "urgent" } });
    fireEvent.change(screen.getByLabelText("截止状态"), { target: { value: "overdue" } });
    fireEvent.change(screen.getByLabelText("排序方式"), { target: { value: "risk_desc" } });

    expect(changes).toHaveBeenLastCalledWith({
      q: "Alpha Bottle",
      dataSource: "test",
      risk: "yes",
      missing: "no",
      sort: "risk_desc",
      assignment: "any",
      priority: "urgent",
      overdue: "overdue",
    });
    expect(screen.getByText("共 45 个匹配任务")).toBeInTheDocument();
    expect(screen.getByText("第 2 / 3 页")).toBeInTheDocument();
    expect(screen.getByText("没有符合当前条件的任务")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "清空条件" }));
    expect(changes).toHaveBeenLastCalledWith(EMPTY_QUEUE_CONTROLS);
    expect(screen.getByLabelText("资料真实来源")).toHaveValue("");
    expect(screen.getByLabelText("风险文案")).toHaveValue("any");
  });

  it("按总页数启用或禁用上一页和下一页", () => {
    const onPageChange = vi.fn();
    render(
      <QueueSidebar
        filter="all"
        tasks={[]}
        selectedId={null}
        loading={false}
        error={null}
        total={45}
        page={0}
        pageSize={20}
        controls={EMPTY_QUEUE_CONTROLS}
        currentUserId="user-1"
        selectedForExport={new Set()}
        exporting={false}
        exportError={null}
        onFilterChange={vi.fn()}
        onControlsChange={vi.fn()}
        onPageChange={onPageChange}
        onSelect={vi.fn()}
        onRefresh={vi.fn()}
        onNewTask={vi.fn()}
        onBatchImport={vi.fn()}
        onToggleExport={vi.fn()}
        onSelectPageForExport={vi.fn()}
        onBatchExport={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: "上一页" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(onPageChange).toHaveBeenCalledWith(1);
  });

  it("已通过队列可以选择本页任务并批量导出 CSV 或 JSON", () => {
    const onToggleExport = vi.fn();
    const onSelectPageForExport = vi.fn();
    const onBatchExport = vi.fn();
    const task = {
      id: "task-12345678",
      sku: "APPROVED-1",
      product_name: "Approved Bottle",
      target_marketplace: "amazon_us" as const,
      data_source: "constructed_sample" as const,
      trial_cohort: null,
      assigned_reviewer_id: null,
      assigned_reviewer_name: null,
      assigned_at: null,
      status: "approved" as const,
      priority: "normal" as const,
      due_at: null,
      is_overdue: false,
      generator_model: "fake-model",
      current_version: 1,
      missing_fields: [],
      risk_finding_count: 0,
      reviewer_name: "主管李",
      reviewed_at: "2026-12-31T00:00:00+00:00",
      created_at: "2026-12-30T00:00:00+00:00",
      updated_at: "2026-12-31T00:00:00+00:00",
    };
    render(
      <QueueSidebar
        filter="approved"
        tasks={[task]}
        selectedId="task-12345678"
        loading={false}
        error={null}
        total={1}
        page={0}
        pageSize={20}
        controls={EMPTY_QUEUE_CONTROLS}
        currentUserId="user-1"
        selectedForExport={new Set([task.id])}
        exporting={false}
        exportError={null}
        onFilterChange={vi.fn()}
        onControlsChange={vi.fn()}
        onPageChange={vi.fn()}
        onSelect={vi.fn()}
        onRefresh={vi.fn()}
        onNewTask={vi.fn()}
        onBatchImport={vi.fn()}
        onToggleExport={onToggleExport}
        onSelectPageForExport={onSelectPageForExport}
        onBatchExport={onBatchExport}
      />,
    );

    const checkbox = screen.getByRole("checkbox");
    expect(checkbox).toBeChecked();
    fireEvent.click(checkbox);
    expect(onToggleExport).toHaveBeenCalledWith(task.id);
    fireEvent.click(screen.getByRole("button", { name: "取消本页" }));
    expect(onSelectPageForExport).toHaveBeenCalledWith([task.id], false);
    fireEvent.click(screen.getByRole("button", { name: "批量 CSV" }));
    fireEvent.click(screen.getByRole("button", { name: "批量 JSON" }));
    expect(onBatchExport).toHaveBeenNthCalledWith(1, "csv");
    expect(onBatchExport).toHaveBeenNthCalledWith(2, "json");
  });
});
