// 执行中心预检测试: 验证提交门禁、固定中文、状态清除和旧幂等键读回路径.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api";
import type {
  ExecutionDetail,
  ExecutionPlatform,
  ExecutionPreflightIssueCode,
  ExecutionPreflightResponse,
  ListingTaskSummary,
} from "../types";

const apiMocks = vi.hoisted(() => ({
  listExecutions: vi.fn(),
  listExecutionPlatforms: vi.fn(),
  listListingTasks: vi.fn(),
  preflightExecutions: vi.fn(),
  submitListingToPlatform: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, ...apiMocks };
});

import ExecutionCenter from "../components/ExecutionCenter";

const RAW_SENSITIVE_MESSAGE =
  "postgresql://preflight:DB_PASSWORD_DO_NOT_LEAK@127.0.0.1/sellerflow";

/** 构造执行中心候选列表所需的最小已批准任务摘要. */
function task(index: number): ListingTaskSummary {
  return {
    id: `task-${index}`,
    sku: `SKU-${index}`,
    product_name: `商品 ${index}`,
  } as ListingTaskSummary;
}

/** 构造正式提交成功后展示所需的最小执行任务. */
function execution(taskId = "task-1", platform: ExecutionPlatform = "sandbox"): ExecutionDetail {
  return {
    id: `execution-${taskId}`,
    listing_task_id: taskId,
    listing_version: 1,
    sku: `SKU-${taskId.split("-").at(-1) ?? "1"}`,
    platform,
    external_id: `${platform}-${taskId}`,
    status: "active",
    actor: "运营小王",
    last_error: null,
    retryable_action: null,
    inventory_quantity: null,
    paused_by_inventory: false,
    created_at: "2027-01-02T00:00:00Z",
    updated_at: "2027-01-02T00:01:00Z",
    actions: [],
    events: [],
  };
}

/** 构造按请求顺序全部通过的预检响应. */
function passingPreflight(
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

/** 构造带任意原始服务端文案的阻断响应, 验证页面只展示前端固定中文. */
function blockedPreflight(
  platform: ExecutionPlatform,
  taskId: string,
  code: ExecutionPreflightIssueCode,
): ExecutionPreflightResponse {
  return {
    platform,
    submittable: false,
    items: [
      {
        listing_task_id: taskId,
        submittable: false,
        issues: [{ code, message: RAW_SENSITIVE_MESSAGE }],
      },
    ],
  };
}

/** 创建可由测试精确控制完成时点的异步结果. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

beforeEach(() => {
  apiMocks.listExecutions.mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
  apiMocks.listExecutionPlatforms.mockResolvedValue({
    items: [
      { platform: "sandbox", available: true },
      { platform: "shopify", available: true },
    ],
  });
  apiMocks.listListingTasks.mockResolvedValue({
    items: [task(1)],
    total: 1,
    limit: 50,
    offset: 0,
  });
  apiMocks.preflightExecutions.mockImplementation(
    async (platform: ExecutionPlatform, taskIds: string[]) =>
      passingPreflight(platform, taskIds),
  );
  apiMocks.submitListingToPlatform.mockImplementation(
    async (taskId: string, _key: string, _actor: string, platform: ExecutionPlatform) =>
      execution(taskId, platform),
  );
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("执行中心发布前预检", () => {
  /** 正式提交必须等待预检完成, 页面在等待正式响应时展示通过结论. */
  it("先预检再正式提交并展示通过结论", async () => {
    const pending = deferred<ExecutionDetail>();
    apiMocks.submitListingToPlatform.mockReturnValueOnce(pending.promise);
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    const submit = await screen.findByRole("button", { name: "提交到模拟平台" });
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);

    expect(await screen.findByText("发布前预检通过")).toBeInTheDocument();
    await waitFor(() => expect(apiMocks.submitListingToPlatform).toHaveBeenCalledTimes(1));
    expect(apiMocks.preflightExecutions).toHaveBeenLastCalledWith("sandbox", ["task-1"]);
    expect(apiMocks.preflightExecutions.mock.invocationCallOrder[0]).toBeLessThan(
      apiMocks.submitListingToPlatform.mock.invocationCallOrder[0]!,
    );

    await act(async () => {
      pending.resolve(execution("task-1"));
      await pending.promise;
    });
    expect(await screen.findByText(/模拟平台已确认上架/)).toBeInTheDocument();
  });

  /** 版本失效、重复执行、平台不可用和白名单失败都必须固定中文阻断且不提交. */
  it.each([
    {
      code: "approved_version_not_current" as const,
      fixedMessage: "已批准版本不是当前版本",
    },
    {
      code: "effective_execution_exists" as const,
      fixedMessage: "该草稿已有有效执行任务",
    },
    {
      code: "platform_unavailable" as const,
      fixedMessage: "目标平台未装配可用适配器",
    },
    {
      code: "approved_payload_invalid" as const,
      fixedMessage: "定稿无法构造可提交的平台白名单载荷",
    },
  ])("阻断问题 $code 时展示固定中文且零正式提交", async ({ code, fixedMessage }) => {
    apiMocks.preflightExecutions.mockResolvedValue(
      blockedPreflight("sandbox", "task-1", code),
    );
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    const submit = await screen.findByRole("button", { name: "提交到模拟平台" });
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("发布前预检阻断");
    expect(alert).toHaveTextContent(fixedMessage);
    expect(alert).not.toHaveTextContent(RAW_SENSITIVE_MESSAGE);
    await waitFor(() => expect(submit).toBeEnabled());
    expect(apiMocks.submitListingToPlatform).not.toHaveBeenCalled();
  });

  /** 切换目标平台或审核任务后, 上一任务的预检结论必须立即清除. */
  it("平台或任务变化时清除已有预检结果", async () => {
    apiMocks.listListingTasks.mockResolvedValue({
      items: [task(1), task(2)],
      total: 2,
      limit: 50,
      offset: 0,
    });
    apiMocks.preflightExecutions.mockImplementation(
      async (platform: ExecutionPlatform, taskIds: string[]) =>
        blockedPreflight(platform, taskIds[0]!, "approved_version_not_current"),
    );
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    const submit = await screen.findByRole("button", { name: "提交到模拟平台" });
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);
    expect(await screen.findByText("发布前预检阻断")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("提交目标平台"), {
      target: { value: "shopify" },
    });
    await waitFor(() =>
      expect(screen.queryByText("发布前预检阻断")).not.toBeInTheDocument(),
    );

    const shopifySubmit = await screen.findByRole("button", {
      name: "提交到Shopify 开发测试店",
    });
    fireEvent.click(shopifySubmit);
    expect(await screen.findByText("发布前预检阻断")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("选择已批准草稿"), {
      target: { value: "task-2" },
    });
    await waitFor(() =>
      expect(screen.queryByText("发布前预检阻断")).not.toBeInTheDocument(),
    );
  });

  /** 正式提交网络失败后保留原键; 仅因有效执行被阻断时可安全读回原结果. */
  it("旧幂等键唯一命中有效执行时允许正式接口读回原结果", async () => {
    apiMocks.submitListingToPlatform
      .mockRejectedValueOnce(new ApiError(0, "正式提交连接中断"))
      .mockResolvedValueOnce(execution("task-1"));
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    const submit = await screen.findByRole("button", { name: "提交到模拟平台" });
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);
    expect(await screen.findByRole("alert")).toHaveTextContent("可以直接重试");
    expect(apiMocks.submitListingToPlatform).toHaveBeenCalledTimes(1);
    const firstKey = apiMocks.submitListingToPlatform.mock.calls[0]?.[1];
    await waitFor(() => expect(submit).toBeEnabled());

    apiMocks.preflightExecutions.mockResolvedValue(
      blockedPreflight("sandbox", "task-1", "effective_execution_exists"),
    );
    fireEvent.click(submit);

    await waitFor(() => expect(apiMocks.submitListingToPlatform).toHaveBeenCalledTimes(2));
    expect(apiMocks.submitListingToPlatform.mock.calls[1]?.[1]).toBe(firstKey);
    expect(apiMocks.submitListingToPlatform.mock.calls[1]?.[0]).toBe("task-1");
  });
});
