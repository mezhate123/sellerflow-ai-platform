// 批量 sandbox 提交面板测试: 验证成功、部分失败、重试、批次停止、防重复和幂等键复用.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ submitListingToPlatform: vi.fn() }));

vi.mock("../api", async () => ({
  ...(await vi.importActual<typeof import("../api")>("../api")),
  ...mocks,
}));

import { ApiError } from "../api";
import BatchSandboxSubmitPanel from "../components/BatchSandboxSubmitPanel";
import type { ExecutionDetail, ExecutionStatus, ListingTaskSummary } from "../types";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

/** 构造批量候选所需的已批准任务摘要. */
function task(id: string, sku = id.toUpperCase()): ListingTaskSummary {
  return { id, sku, product_name: `商品 ${id}` } as ListingTaskSummary;
}

/** 构造模拟平台返回的执行结果. */
function execution(
  taskId: string,
  status: ExecutionStatus = "active",
  lastError: string | null = null,
): ExecutionDetail {
  return {
    id: `execution-${taskId}`,
    listing_task_id: taskId,
    external_id: status === "active" ? `sandbox-${taskId}` : null,
    status,
    last_error: lastError,
  } as ExecutionDetail;
}

/** 渲染面板并返回两个父级观察回调. */
function renderPanel(tasks: ListingTaskSummary[]) {
  const onExecutionChanged = vi.fn();
  const onRunningChange = vi.fn();
  render(
    <BatchSandboxSubmitPanel
      availableTasks={tasks}
      operator="运营小王"
      onExecutionChanged={onExecutionChanged}
      onRunningChange={onRunningChange}
    />,
  );
  return { onExecutionChanged, onRunningChange };
}

describe("批量提交已批准定稿到 sandbox", () => {
  it("三份全部成功时使用三个独立幂等键且成功项不能再次提交", async () => {
    const tasks = [task("task-a"), task("task-b"), task("task-c")];
    mocks.submitListingToPlatform.mockImplementation(async (taskId: string) => execution(taskId));
    const { onExecutionChanged, onRunningChange } = renderPanel(tasks);

    for (const item of tasks) fireEvent.click(screen.getByLabelText(`选择 ${item.sku}`));
    fireEvent.click(screen.getByRole("button", { name: "批量提交到模拟平台（3）" }));

    expect(await screen.findByText("已确认成功 3 · 失败 0 · 等待 0 · 提交中 0")).toBeInTheDocument();
    expect(mocks.submitListingToPlatform).toHaveBeenCalledTimes(3);
    const keys = mocks.submitListingToPlatform.mock.calls.map((call) => call[1] as string);
    expect(new Set(keys).size).toBe(3);
    expect(mocks.submitListingToPlatform.mock.calls.every((call) => call[2] === "运营小王")).toBe(true);
    expect(onExecutionChanged).toHaveBeenCalledTimes(3);
    expect(onRunningChange.mock.calls.map((call) => call[0])).toEqual([true, false]);
    expect(screen.getByRole("button", { name: "批量提交到模拟平台（0）" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /重试\/继续未完成/ })).not.toBeInTheDocument();
  });

  it("部分失败不清掉成功项, 网络未确认项继续时复用原幂等键", async () => {
    const tasks = [task("task-a"), task("task-b")];
    mocks.submitListingToPlatform
      .mockResolvedValueOnce(execution("task-a"))
      .mockRejectedValueOnce(new ApiError(0, "连接中断"))
      .mockResolvedValueOnce(execution("task-b"));
    renderPanel(tasks);

    fireEvent.click(screen.getByLabelText("全选可提交草稿"));
    fireEvent.click(screen.getByRole("button", { name: "批量提交到模拟平台（2）" }));

    expect(await screen.findByText("已确认成功 1 · 失败 1 · 等待 0 · 提交中 0")).toBeInTheDocument();
    expect(screen.getByText(/请求结果未确认：连接中断。继续时会复用原幂等键/)).toBeInTheDocument();
    const firstWave = mocks.submitListingToPlatform.mock.calls.map((call) => ({
      taskId: call[0] as string,
      key: call[1] as string,
    }));
    expect(new Set(firstWave.map((item) => item.key)).size).toBe(2);

    fireEvent.click(screen.getByRole("button", { name: "重试/继续未完成 1 份" }));
    expect(await screen.findByText("已确认成功 2 · 失败 0 · 等待 0 · 提交中 0")).toBeInTheDocument();
    expect(mocks.submitListingToPlatform).toHaveBeenCalledTimes(3);
    expect(mocks.submitListingToPlatform.mock.calls.filter((call) => call[0] === "task-a")).toHaveLength(1);
    const taskBCalls = mocks.submitListingToPlatform.mock.calls.filter((call) => call[0] === "task-b");
    expect(taskBCalls).toHaveLength(2);
    expect(taskBCalls[1][1]).toBe(taskBCalls[0][1]);
  });

  it("后端明确失败后继续重试会为新提交尝试生成新幂等键", async () => {
    mocks.submitListingToPlatform
      .mockResolvedValueOnce(execution("task-failed", "failed", "供应商拒绝"))
      .mockResolvedValueOnce(execution("task-failed"));
    renderPanel([task("task-failed")]);

    fireEvent.click(screen.getByLabelText("全选可提交草稿"));
    fireEvent.click(screen.getByRole("button", { name: "批量提交到模拟平台（1）" }));

    expect(await screen.findByText("平台明确拒绝：供应商拒绝")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重试/继续未完成 1 份" }));
    expect(await screen.findByText("已确认成功 1 · 失败 0 · 等待 0 · 提交中 0")).toBeInTheDocument();
    expect(mocks.submitListingToPlatform).toHaveBeenCalledTimes(2);
    expect(mocks.submitListingToPlatform.mock.calls[1][1]).not.toBe(
      mocks.submitListingToPlatform.mock.calls[0][1],
    );
  });

  it("七份任务在五份小批次后停止, 继续时只提交剩余两份且不重复成功项", async () => {
    const tasks = Array.from({ length: 7 }, (_, index) => task(`task-${index + 1}`));
    const pending: Array<{ taskId: string; resolve: (value: ExecutionDetail) => void }> = [];
    mocks.submitListingToPlatform.mockImplementation(
      (taskId: string) => new Promise<ExecutionDetail>((resolve) => pending.push({ taskId, resolve })),
    );
    renderPanel(tasks);

    fireEvent.click(screen.getByLabelText("全选可提交草稿"));
    fireEvent.click(screen.getByRole("button", { name: "批量提交到模拟平台（7）" }));
    await waitFor(() => expect(mocks.submitListingToPlatform).toHaveBeenCalledTimes(5));
    fireEvent.click(screen.getByRole("button", { name: "停止后续批次" }));
    expect(screen.getByRole("button", { name: "将在当前批次完成后停止…" })).toBeDisabled();

    await act(async () => {
      for (const item of pending) item.resolve(execution(item.taskId));
      await Promise.resolve();
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "重试/继续未完成 2 份" })).toBeEnabled(),
    );
    expect(mocks.submitListingToPlatform).toHaveBeenCalledTimes(5);
    expect(screen.getByText("已确认成功 5 · 失败 0 · 等待 2 · 提交中 0")).toBeInTheDocument();
    expect(screen.getAllByText(/已在当前小批次结束后停止/)).toHaveLength(2);

    mocks.submitListingToPlatform.mockImplementation(async (taskId: string) => execution(taskId));
    fireEvent.click(screen.getByRole("button", { name: "重试/继续未完成 2 份" }));
    expect(await screen.findByText("已确认成功 7 · 失败 0 · 等待 0 · 提交中 0")).toBeInTheDocument();
    expect(mocks.submitListingToPlatform).toHaveBeenCalledTimes(7);
    expect(mocks.submitListingToPlatform.mock.calls.slice(5).map((call) => call[0])).toEqual([
      "task-6",
      "task-7",
    ]);
    const keys = mocks.submitListingToPlatform.mock.calls.map((call) => call[1] as string);
    expect(new Set(keys).size).toBe(7);
  });
});
