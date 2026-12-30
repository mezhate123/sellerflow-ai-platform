// 规则配置测试: 验证当前版本展示、真实更新、幂等重试和前端输入边界.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { InventoryRuleHistory } from "../types";

const apiMocks = vi.hoisted(() => ({
  getInventoryRule: vi.fn(),
  updateInventoryRule: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, ...apiMocks };
});

import RuleConfiguration from "../components/RuleConfiguration";

const INITIAL: InventoryRuleHistory = {
  current: {
    rule_key: "sandbox-low-stock-pause",
    scope: "sandbox_inventory",
    version: 1,
    enabled: true,
    threshold: 0,
    actor: "系统默认",
    reason: "初始规则",
    updated_at: "2026-12-30T10:00:00+00:00",
  },
  history: [
    {
      rule_key: "sandbox-low-stock-pause",
      scope: "sandbox_inventory",
      version: 1,
      enabled: true,
      threshold: 0,
      actor: "系统默认",
      reason: "初始规则",
      updated_at: "2026-12-30T10:00:00+00:00",
    },
  ],
};

const UPDATED: InventoryRuleHistory = {
  current: {
    ...INITIAL.current,
    version: 2,
    threshold: 5,
    actor: "运营小王",
    reason: "低库存阈值改为 5",
    updated_at: "2026-12-30T10:10:00+00:00",
  },
  history: [
    {
      ...INITIAL.current,
      version: 2,
      threshold: 5,
      actor: "运营小王",
      reason: "低库存阈值改为 5",
      updated_at: "2026-12-30T10:10:00+00:00",
    },
    ...INITIAL.history,
  ],
};

beforeEach(() => {
  apiMocks.getInventoryRule.mockResolvedValue(INITIAL);
  apiMocks.updateInventoryRule.mockResolvedValue(UPDATED);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("sandbox 库存规则配置", () => {
  it("读取当前规则、未认证身份边界和不可变版本历史", async () => {
    render(<RuleConfiguration operator="运营小王" />);

    expect(await screen.findByText("规则已启用")).toBeInTheDocument();
    expect(screen.getByText("库存 ≤ 0")).toBeInTheDocument();
    expect(screen.getByText("1 个版本")).toBeInTheDocument();
    expect(screen.getByText(/不是经认证的审批身份/)).toBeInTheDocument();
    expect(screen.getByLabelText("变更操作人（未认证）")).toHaveValue("运营小王");
    expect(apiMocks.getInventoryRule).toHaveBeenCalledOnce();
  });

  it("基于预期版本保存阈值并展示新版本和成功提示", async () => {
    render(<RuleConfiguration operator="运营小王" />);
    await screen.findByText("规则已启用");
    fireEvent.change(screen.getByLabelText("低库存阈值（含等于）"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("变更原因"), { target: { value: "低库存阈值改为 5" } });
    fireEvent.click(screen.getByRole("button", { name: "保存新版本" }));

    await waitFor(() => {
      expect(apiMocks.updateInventoryRule).toHaveBeenCalledWith({
        expected_version: 1,
        enabled: true,
        threshold: 5,
        actor: "运营小王",
        reason: "低库存阈值改为 5",
        idempotency_key: expect.stringMatching(/^rule-/),
      });
    });
    expect(await screen.findByText("规则已保存为 v2，后续库存上报将使用新配置。")).toBeInTheDocument();
    expect(screen.getByText("2 个版本")).toBeInTheDocument();
  });

  it("网络失败后相同内容重试复用同一幂等键", async () => {
    apiMocks.updateInventoryRule
      .mockRejectedValueOnce(new Error("网络暂时中断"))
      .mockResolvedValueOnce(UPDATED);
    render(<RuleConfiguration operator="运营小王" />);
    await screen.findByText("规则已启用");
    fireEvent.change(screen.getByLabelText("低库存阈值（含等于）"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("变更原因"), { target: { value: "低库存阈值改为 5" } });
    fireEvent.click(screen.getByRole("button", { name: "保存新版本" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("网络暂时中断");

    fireEvent.click(screen.getByRole("button", { name: "保存新版本" }));
    await waitFor(() => expect(apiMocks.updateInventoryRule).toHaveBeenCalledTimes(2));
    const firstKey = apiMocks.updateInventoryRule.mock.calls[0]?.[0].idempotency_key;
    const secondKey = apiMocks.updateInventoryRule.mock.calls[1]?.[0].idempotency_key;
    expect(secondKey).toBe(firstKey);
  });

  it("负数或小数阈值在前端被拦截且不会提交更新", async () => {
    render(<RuleConfiguration operator="运营小王" />);
    await screen.findByText("规则已启用");
    fireEvent.change(screen.getByLabelText("低库存阈值（含等于）"), { target: { value: "1.5" } });
    fireEvent.change(screen.getByLabelText("变更原因"), { target: { value: "无效阈值测试" } });
    fireEvent.click(screen.getByRole("button", { name: "保存新版本" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("0 到 1000000 之间的整数");
    expect(apiMocks.updateInventoryRule).not.toHaveBeenCalled();
  });
});
