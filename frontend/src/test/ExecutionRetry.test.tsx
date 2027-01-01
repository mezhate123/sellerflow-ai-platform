// 执行失败重试测试: 验证入口边界、原因校验、幂等键复用和再次失败时的输入保留.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ExecutionDetail } from "../types";

const apiMocks = vi.hoisted(() => ({
  listExecutions: vi.fn(),
  listExecutionPlatforms: vi.fn(),
  listListingTasks: vi.fn(),
  retryExecution: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, ...apiMocks };
});

import ExecutionCenter from "../components/ExecutionCenter";

const BASE: ExecutionDetail = {
  id: "execution-retry-1",
  listing_task_id: "task-approved-1",
  listing_version: 1,
  sku: "BTL-RETRY-01",
  platform: "sandbox",
  external_id: null,
  status: "failed",
  actor: "运营小王",
  last_error: "平台临时校验失败",
  retryable_action: "submit_listing",
  inventory_quantity: null,
  paused_by_inventory: false,
  created_at: "2026-12-31T12:00:00+00:00",
  updated_at: "2026-12-31T12:01:00+00:00",
  actions: [
    {
      id: "action-failed-1",
      action_type: "submit_listing",
      idempotency_key: "submit-old",
      status: "failed",
      actor: "运营小王",
      error: "平台临时校验失败",
      created_at: "2026-12-31T12:00:00+00:00",
      updated_at: "2026-12-31T12:01:00+00:00",
    },
  ],
  events: [],
};

const RETRIED: ExecutionDetail = {
  ...BASE,
  status: "active",
  external_id: "sandbox-BTL-RETRY-01-1",
  last_error: null,
  retryable_action: null,
  actions: [
    ...BASE.actions,
    {
      id: "action-success-2",
      action_type: "submit_listing",
      idempotency_key: "submit-retry-key",
      status: "succeeded",
      actor: "运营小王",
      error: null,
      created_at: "2026-12-31T12:02:00+00:00",
      updated_at: "2026-12-31T12:02:00+00:00",
    },
  ],
  events: [
    {
      id: 2,
      event_type: "retry_requested",
      actor: "运营小王",
      occurred_at: "2026-12-31T12:02:00+00:00",
      detail: "重试失败的提交动作: 已确认平台未创建商品",
    },
  ],
};

beforeEach(() => {
  apiMocks.listExecutions.mockResolvedValue({
    items: [BASE],
    total: 1,
    limit: 20,
    offset: 0,
  });
  apiMocks.listExecutionPlatforms.mockResolvedValue({
    items: [
      { platform: "sandbox", available: true },
      { platform: "shopify", available: false },
    ],
  });
  apiMocks.listListingTasks.mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
  apiMocks.retryExecution.mockResolvedValue(RETRIED);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("执行中心失败动作重试", () => {
  it("失败提交填写原因后重试, 成功后更新状态并移除重试入口", async () => {
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    expect(await screen.findByRole("heading", { name: "重试失败的提交动作" })).toBeInTheDocument();
    expect(screen.getByText(/平台已明确拒绝上一次提交/)).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "重试提交动作" });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/重试原因/), {
      target: { value: "已确认平台未创建商品并修复校验条件" },
    });
    // 输入原因后等待 React 完成可用状态更新, 避免在按钮仍禁用时点击导致漏掉重试调用.
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);

    await waitFor(() => {
      expect(apiMocks.retryExecution).toHaveBeenCalledWith(
        "execution-retry-1",
        expect.stringMatching(/^retry-/),
        "运营小王",
        "已确认平台未创建商品并修复校验条件",
      );
    });
    expect(await screen.findByText(/重试成功，平台状态为 可售中/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "重试失败的提交动作" })).not.toBeInTheDocument();
  });

  it("网络失败保留原因, 再次点击复用同一个幂等键", async () => {
    apiMocks.retryExecution
      .mockRejectedValueOnce(new Error("网络暂时不可用"))
      .mockResolvedValueOnce(RETRIED);
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);
    await screen.findByRole("heading", { name: "重试失败的提交动作" });
    const textarea = screen.getByLabelText(/重试原因/);
    fireEvent.change(textarea, { target: { value: "确认无副作用后再次提交" } });
    fireEvent.click(screen.getByRole("button", { name: "重试提交动作" }));

    expect(await screen.findByText(/本次网络重试会复用同一个幂等键/)).toBeInTheDocument();
    expect(textarea).toHaveValue("确认无副作用后再次提交");
    await waitFor(() => expect(screen.getByRole("button", { name: "重试提交动作" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "重试提交动作" }));

    await waitFor(() => expect(apiMocks.retryExecution).toHaveBeenCalledTimes(2));
    const firstKey = apiMocks.retryExecution.mock.calls[0]?.[1];
    const secondKey = apiMocks.retryExecution.mock.calls[1]?.[1];
    expect(secondKey).toBe(firstKey);
  });

  /** 实际切换到另一条失败任务时必须清空上一条任务的重试理由. */
  it("切换执行任务时清空重试理由", async () => {
    const second: ExecutionDetail = {
      ...BASE,
      id: "execution-retry-2",
      sku: "BTL-RETRY-02",
    };
    apiMocks.listExecutions.mockResolvedValue({
      items: [BASE, second],
      total: 2,
      limit: 20,
      offset: 0,
    });
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    expect(await screen.findByRole("heading", { name: "重试失败的提交动作" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/重试原因/), {
      target: { value: "确认第一条任务无副作用" },
    });
    fireEvent.click(screen.getByRole("button", { name: /BTL-RETRY-02/ }));

    expect(
      await screen.findByRole("heading", { name: "BTL-RETRY-02 · 执行失败" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/重试原因/)).toHaveValue("");
  });

  it("暂停再次被明确拒绝时继续显示重试入口并保留原因", async () => {
    const failedPause: ExecutionDetail = {
      ...BASE,
      status: "active",
      external_id: "sandbox-BTL-RETRY-01-1",
      last_error: "商品状态不允许暂停",
      retryable_action: "pause_listing",
      actions: [
        { ...BASE.actions[0]!, id: "submit-ok", action_type: "submit_listing", status: "succeeded", error: null },
        { ...BASE.actions[0]!, id: "pause-failed", action_type: "pause_listing", status: "failed", error: "商品状态不允许暂停" },
      ],
    };
    const failedAgain: ExecutionDetail = {
      ...failedPause,
      actions: [
        ...failedPause.actions,
        { ...failedPause.actions[1]!, id: "pause-failed-again", idempotency_key: "pause-retry-key" },
      ],
    };
    apiMocks.listExecutions.mockResolvedValue({ items: [failedPause], total: 1, limit: 20, offset: 0 });
    apiMocks.retryExecution.mockResolvedValue(failedAgain);
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    expect(await screen.findByRole("heading", { name: "重试失败的暂停动作" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "暂停商品" })).not.toBeInTheDocument();
    const textarea = screen.getByLabelText(/重试原因/);
    fireEvent.change(textarea, { target: { value: "已核对平台暂停条件恢复" } });
    fireEvent.click(screen.getByRole("button", { name: "重试暂停动作" }));

    expect(await screen.findByText(/重试仍被平台明确拒绝/)).toBeInTheDocument();
    expect(textarea).toHaveValue("已核对平台暂停条件恢复");
    expect(screen.getByRole("heading", { name: "重试失败的暂停动作" })).toBeInTheDocument();
  });

  it("结果未知的任务只允许先对账, 不显示直接重试入口", async () => {
    const unknown: ExecutionDetail = {
      ...BASE,
      status: "reconciling",
      external_id: "sandbox-BTL-RETRY-01-1",
      last_error: "平台响应超时或连接中断, 结果待对账",
      retryable_action: null,
      actions: [
        { ...BASE.actions[0]!, action_type: "submit_listing", status: "succeeded", error: null },
        { ...BASE.actions[0]!, id: "pause-unknown", action_type: "pause_listing", status: "unknown", error: "结果未知" },
      ],
    };
    apiMocks.listExecutions.mockResolvedValue({ items: [unknown], total: 1, limit: 20, offset: 0 });
    render(<ExecutionCenter operator="运营小王" onOperatorChange={vi.fn()} />);

    expect(await screen.findByRole("button", { name: "读回平台结果并核账" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /重试失败/ })).not.toBeInTheDocument();
    expect(screen.getByText(/系统不会自动重发写入命令/)).toBeInTheDocument();
  });
});
