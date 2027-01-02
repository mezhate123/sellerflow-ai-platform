// 平台选择测试: 验证能力驱动的可选状态、显式平台提交、跨平台幂等隔离与失败重试.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api";
import type {
  ExecutionDetail,
  ExecutionPlatform,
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

const APPROVED_TASK = {
  id: "task-approved-1",
  sku: "SKU-PLATFORM-01",
  product_name: "平台选择测试商品",
} as ListingTaskSummary;

/** 构造执行中心展示详情所需的最小完整执行记录. */
function execution(platform: ExecutionPlatform): ExecutionDetail {
  return {
    id: `execution-${platform}`,
    listing_task_id: APPROVED_TASK.id,
    listing_version: 1,
    sku: APPROVED_TASK.sku,
    platform,
    external_id: `${platform}-${APPROVED_TASK.sku}`,
    status: "active",
    actor: "运营小王",
    last_error: null,
    retryable_action: null,
    inventory_quantity: null,
    paused_by_inventory: false,
    created_at: "2026-12-31T12:00:00+00:00",
    updated_at: "2026-12-31T12:01:00+00:00",
    actions: [],
    events: [],
  };
}

/** 构造按请求顺序全部可提交的预检响应, 让平台选择用例进入正式提交分支. */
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

beforeEach(() => {
  apiMocks.listExecutions.mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
  apiMocks.listExecutionPlatforms.mockResolvedValue({
    items: [
      { platform: "sandbox", available: true },
      { platform: "shopify", available: true },
    ],
  });
  apiMocks.listListingTasks.mockResolvedValue({
    items: [APPROVED_TASK],
    total: 1,
    limit: 50,
    offset: 0,
  });
  apiMocks.preflightExecutions.mockImplementation(
    async (platform: ExecutionPlatform, taskIds: string[]) =>
      preflightResponse(platform, taskIds),
  );
  apiMocks.submitListingToPlatform.mockImplementation(
    async (_taskId: string, _key: string, _actor: string, platform: ExecutionPlatform) =>
      execution(platform),
  );
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("平台执行中心平台选择", () => {
  it("默认选择 sandbox，Shopify 未启用时选项不可选", async () => {
    apiMocks.listExecutionPlatforms.mockResolvedValue({
      items: [
        { platform: "sandbox", available: true },
        { platform: "shopify", available: false },
      ],
    });
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    const select = await screen.findByLabelText("提交目标平台");
    await waitFor(() => expect(select).toBeEnabled());

    expect(select).toHaveValue("sandbox");
    expect(screen.getByRole("option", { name: "Shopify 开发测试店（未启用）" })).toBeDisabled();
    expect(screen.getByText("SANDBOX · 模拟平台")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "提交内部定稿到模拟平台" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "提交到模拟平台" })).toBeEnabled();
  });

  it("Shopify 显式启用后可切换并以 shopify 平台提交", async () => {
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    const select = await screen.findByLabelText("提交目标平台");
    await waitFor(() => expect(select).toBeEnabled());
    expect(screen.getByRole("option", { name: "Shopify 开发测试店" })).toBeEnabled();

    fireEvent.change(select, { target: { value: "shopify" } });

    expect(screen.getByText("SHOPIFY · 开发测试店")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "提交内部定稿到Shopify 开发测试店" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "提交到Shopify 开发测试店" }));

    await waitFor(() => {
      expect(apiMocks.submitListingToPlatform).toHaveBeenCalledWith(
        APPROVED_TASK.id,
        expect.stringMatching(/^submit-/),
        "运营小王",
        "shopify",
      );
    });
    expect(await screen.findByText(/Shopify 开发测试店已确认上架/)).toBeInTheDocument();
  });

  it("同一草稿切换平台后不会复用另一平台的幂等键", async () => {
    apiMocks.submitListingToPlatform
      .mockRejectedValueOnce(new ApiError(0, "网络暂时不可用"))
      .mockResolvedValueOnce(execution("shopify"));
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    const select = await screen.findByLabelText("提交目标平台");
    await waitFor(() => expect(select).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "提交到模拟平台" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("网络暂时不可用");

    fireEvent.change(select, { target: { value: "shopify" } });
    fireEvent.click(screen.getByRole("button", { name: "提交到Shopify 开发测试店" }));

    await waitFor(() => expect(apiMocks.submitListingToPlatform).toHaveBeenCalledTimes(2));
    const sandboxCall = apiMocks.submitListingToPlatform.mock.calls[0];
    const shopifyCall = apiMocks.submitListingToPlatform.mock.calls[1];
    expect(sandboxCall?.[3]).toBe("sandbox");
    expect(shopifyCall?.[3]).toBe("shopify");
    expect(shopifyCall?.[1]).not.toBe(sandboxCall?.[1]);
  });

  it("Shopify 返回 503 时显示中文错误，继续重试复用同一幂等键", async () => {
    apiMocks.submitListingToPlatform
      .mockRejectedValueOnce(new ApiError(503, "当前进程未启用 Shopify 开发测试店连接器"))
      .mockResolvedValueOnce(execution("shopify"));
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    const select = await screen.findByLabelText("提交目标平台");
    await waitFor(() => expect(select).toBeEnabled());
    fireEvent.change(select, { target: { value: "shopify" } });
    const submit = screen.getByRole("button", { name: "提交到Shopify 开发测试店" });
    fireEvent.click(submit);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "当前进程未启用 Shopify 开发测试店连接器",
    );
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);

    await waitFor(() => expect(apiMocks.submitListingToPlatform).toHaveBeenCalledTimes(2));
    const firstKey = apiMocks.submitListingToPlatform.mock.calls[0]?.[1];
    const secondKey = apiMocks.submitListingToPlatform.mock.calls[1]?.[1];
    expect(secondKey).toBe(firstKey);
    expect(apiMocks.submitListingToPlatform.mock.calls[1]?.[3]).toBe("shopify");
    expect(await screen.findByText(/Shopify 开发测试店已确认上架/)).toBeInTheDocument();
  });
});
