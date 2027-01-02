// 批量 sandbox 提交面板测试: 验证成功、部分失败、重试、批次停止、防重复和幂等键复用.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  preflightExecutions: vi.fn(),
  submitListingToPlatform: vi.fn(),
}));

vi.mock("../api", async () => ({
  ...(await vi.importActual<typeof import("../api")>("../api")),
  ...mocks,
}));

import { ApiError } from "../api";
import BatchSandboxSubmitPanel from "../components/BatchSandboxSubmitPanel";
import type {
  ExecutionDetail,
  ExecutionPlatform,
  ExecutionPreflightIssueCode,
  ExecutionPreflightResponse,
  ExecutionStatus,
  ListingTaskSummary,
} from "../types";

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

/** 构造按请求顺序全部可提交的预检响应, 供既有批量提交用例通过预检门禁. */
function preflightResponse(
  platform: ExecutionPlatform,
  taskIds: string[],
): ExecutionPreflightResponse {
  return {
    platform,
    submittable: true,
    items: taskIds.map((taskId) => ({
      listing_task_id: taskId,
      submittable: true,
      issues: [],
    })),
  };
}

/** 构造指定任务被阻断的预检响应, 并附带不应进入界面的服务端敏感原文. */
function blockedPreflightResponse(
  taskIds: string[],
  blocked: Record<string, ExecutionPreflightIssueCode[]>,
): ExecutionPreflightResponse {
  const items = taskIds.map((taskId) => {
    const codes = blocked[taskId] ?? [];
    return {
      listing_task_id: taskId,
      submittable: codes.length === 0,
      issues: codes.map((code) => ({
        code,
        message: "postgresql://preflight:DB_PASSWORD_DO_NOT_LEAK@127.0.0.1/sellerflow",
      })),
    };
  });
  return {
    platform: "sandbox",
    submittable: items.every((item) => item.submittable),
    items,
  };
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

beforeEach(() => {
  mocks.preflightExecutions.mockImplementation(
    async (platform: ExecutionPlatform, taskIds: string[]) =>
      preflightResponse(platform, taskIds),
  );
});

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

  /** 部分任务预检阻断时只提交通过项, 阻断项使用固定中文且不会进入继续列表. */
  it("部分任务预检阻断时只提交通过项且阻断项不进入继续列表", async () => {
    const tasks = [task("task-a"), task("task-b")];
    mocks.preflightExecutions.mockResolvedValue(
      blockedPreflightResponse(["task-a", "task-b"], {
        "task-b": ["approved_version_not_current"],
      }),
    );
    mocks.submitListingToPlatform.mockImplementation(async (taskId: string) => execution(taskId));
    renderPanel(tasks);

    fireEvent.click(screen.getByLabelText("全选可提交草稿"));
    fireEvent.click(screen.getByRole("button", { name: "批量提交到模拟平台（2）" }));

    expect(await screen.findByText("已确认成功 1 · 失败 1 · 等待 0 · 提交中 0")).toBeInTheDocument();
    expect(
      screen.getByText("发布前预检完成：可提交 1 份，阻断 1 份。"),
    ).toBeInTheDocument();
    expect(screen.getByText("发布前预检阻断：已批准版本不是当前版本")).toBeInTheDocument();
    expect(screen.queryByText(/DB_PASSWORD_DO_NOT_LEAK/)).not.toBeInTheDocument();
    expect(mocks.submitListingToPlatform).toHaveBeenCalledTimes(1);
    expect(mocks.submitListingToPlatform.mock.calls[0]?.[0]).toBe("task-a");
    expect(
      screen.queryByRole("button", { name: /重试\/继续未完成/ }),
    ).not.toBeInTheDocument();
  });

  /** 超过单次上限的批量任务必须稳定拆成 50 项和 1 项, 预检与正式提交均保持原顺序. */
  it("51 项任务稳定拆分为 50 项和 1 项并保持提交顺序", async () => {
    const tasks = Array.from({ length: 51 }, (_, index) => task(`task-${index + 1}`));
    mocks.submitListingToPlatform.mockImplementation(async (taskId: string) => execution(taskId));
    renderPanel(tasks);

    fireEvent.click(screen.getByLabelText("全选可提交草稿"));
    fireEvent.click(screen.getByRole("button", { name: "批量提交到模拟平台（51）" }));

    expect(await screen.findByText("已确认成功 51 · 失败 0 · 等待 0 · 提交中 0")).toBeInTheDocument();
    expect(mocks.preflightExecutions).toHaveBeenCalledTimes(2);
    expect(mocks.preflightExecutions.mock.calls[0]?.[0]).toBe("sandbox");
    expect(mocks.preflightExecutions.mock.calls[0]?.[1]).toEqual(
      Array.from({ length: 50 }, (_, index) => `task-${index + 1}`),
    );
    expect(mocks.preflightExecutions.mock.calls[1]?.[1]).toEqual(["task-51"]);
    expect(mocks.submitListingToPlatform.mock.calls.map((call) => call[0])).toEqual(
      tasks.map((item) => item.id),
    );
  });

  /** 预检网络异常必须在建键和正式提交前终止, 并把底层错误替换为固定中文. */
  it("预检网络失败时零正式提交并展示固定中文", async () => {
    mocks.preflightExecutions.mockRejectedValue(
      new ApiError(0, "postgresql://preflight:DB_PASSWORD_DO_NOT_LEAK@127.0.0.1/sellerflow"),
    );
    renderPanel([task("task-a")]);

    fireEvent.click(screen.getByLabelText("全选可提交草稿"));
    fireEvent.click(screen.getByRole("button", { name: "批量提交到模拟平台（1）" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "发布前预检暂时不可用，已阻止提交，请稍后重试。",
    );
    expect(screen.queryByText(/DB_PASSWORD_DO_NOT_LEAK/)).not.toBeInTheDocument();
    expect(mocks.submitListingToPlatform).not.toHaveBeenCalled();
  });

  /** 预检响应结构异常属于协议失败, 不应信任其中内容或继续调用正式提交接口. */
  it("预检协议异常时零正式提交并展示固定中文", async () => {
    mocks.preflightExecutions.mockResolvedValue({
      platform: "sandbox",
      submittable: true,
      items: [],
    });
    renderPanel([task("task-a")]);

    fireEvent.click(screen.getByLabelText("全选可提交草稿"));
    fireEvent.click(screen.getByRole("button", { name: "批量提交到模拟平台（1）" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "发布前预检响应格式异常，已阻止提交。",
    );
    expect(mocks.submitListingToPlatform).not.toHaveBeenCalled();
  });

  /** 正式提交网络失败保留旧键后, 仅命中有效执行时再次预检可复用原键安全读回. */
  it("旧幂等键唯一命中有效执行时继续操作复用原键读回", async () => {
    mocks.preflightExecutions
      .mockResolvedValueOnce(preflightResponse("sandbox", ["task-a"]))
      .mockResolvedValueOnce(
        blockedPreflightResponse(["task-a"], {
          "task-a": ["effective_execution_exists"],
        }),
      );
    mocks.submitListingToPlatform
      .mockRejectedValueOnce(new ApiError(0, "连接中断"))
      .mockResolvedValueOnce(execution("task-a"));
    renderPanel([task("task-a")]);

    fireEvent.click(screen.getByLabelText("全选可提交草稿"));
    fireEvent.click(screen.getByRole("button", { name: "批量提交到模拟平台（1）" }));
    expect(await screen.findByText(/请求结果未确认：连接中断/)).toBeInTheDocument();
    expect(mocks.submitListingToPlatform).toHaveBeenCalledTimes(1);
    const originalKey = mocks.submitListingToPlatform.mock.calls[0]?.[1];
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "重试/继续未完成 1 份" })).toBeEnabled(),
    );

    fireEvent.click(screen.getByRole("button", { name: "重试/继续未完成 1 份" }));

    expect(await screen.findByText("已确认成功 1 · 失败 0 · 等待 0 · 提交中 0")).toBeInTheDocument();
    expect(mocks.submitListingToPlatform).toHaveBeenCalledTimes(2);
    expect(mocks.submitListingToPlatform.mock.calls[1]?.[0]).toBe("task-a");
    expect(mocks.submitListingToPlatform.mock.calls[1]?.[1]).toBe(originalKey);
  });

  /** 旧键存在但预检还发现其他阻断问题时不得读回, 并清除旧键避免误用. */
  it("旧幂等键叠加其他预检问题时仍阻断并清除旧键", async () => {
    mocks.preflightExecutions
      .mockResolvedValueOnce(preflightResponse("sandbox", ["task-a"]))
      .mockResolvedValueOnce(
        blockedPreflightResponse(["task-a"], {
          "task-a": ["effective_execution_exists", "approved_version_not_current"],
        }),
      );
    mocks.submitListingToPlatform.mockRejectedValueOnce(new ApiError(0, "连接中断"));
    renderPanel([task("task-a")]);

    fireEvent.click(screen.getByLabelText("全选可提交草稿"));
    fireEvent.click(screen.getByRole("button", { name: "批量提交到模拟平台（1）" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "重试/继续未完成 1 份" })).toBeEnabled(),
    );

    fireEvent.click(screen.getByRole("button", { name: "重试/继续未完成 1 份" }));

    expect(
      await screen.findByText(
        "发布前预检阻断：该草稿已有有效执行任务；已批准版本不是当前版本",
      ),
    ).toBeInTheDocument();
    expect(mocks.submitListingToPlatform).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/^幂等键：/)).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /重试\/继续未完成/ }),
    ).not.toBeInTheDocument();
  });
});
