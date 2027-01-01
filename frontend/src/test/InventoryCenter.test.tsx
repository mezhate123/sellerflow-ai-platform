// 库存中心测试: 验证服务端只读健康视图的摘要、问题筛选、分页和错误恢复.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  InventoryHealthItem,
  InventoryHealthResponse,
  InventoryHealthSummary,
} from "../types";

const apiMocks = vi.hoisted(() => ({
  getInventoryHealth: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, getInventoryHealth: apiMocks.getInventoryHealth };
});

import InventoryCenter from "../components/InventoryCenter";

const EMPTY_SUMMARY: InventoryHealthSummary = {
  total_executions: 0,
  reported_inventory: 0,
  unreported_inventory: 0,
  zero_stock: 0,
  active_stock_total: 0,
  at_or_below_threshold: 0,
  inventory_rule_paused: 0,
  manual_paused: 0,
};

/** 构造一条库存健康记录, 单个测试只覆盖与场景有关的字段. */
function makeItem(overrides: Partial<InventoryHealthItem> = {}): InventoryHealthItem {
  return {
    id: "execution-1",
    listing_task_id: "12345678-abcd-ef00-1234-567890abcdef",
    listing_version: 2,
    sku: "SKU-001",
    platform: "sandbox",
    external_id: "sandbox-SKU-001-1",
    status: "active",
    inventory_quantity: 12,
    paused_by_inventory: false,
    updated_at: "2026-12-30T09:00:00+00:00",
    issues: [],
    ...overrides,
  };
}

/** 构造后端库存健康响应, 允许各测试覆盖摘要或分页字段. */
function makeHealth(
  overrides: Omit<Partial<InventoryHealthResponse>, "summary"> & {
    summary?: Partial<InventoryHealthSummary>;
  } = {},
): InventoryHealthResponse {
  const { summary, ...responseOverrides } = overrides;
  return {
    rule_enabled: true,
    threshold: 5,
    summary: { ...EMPTY_SUMMARY, ...summary },
    items: [],
    total: 0,
    limit: 20,
    offset: 0,
    ...responseOverrides,
  };
}

/** 读取指标卡上的真实数值, 避免页面中相同数字导致测试误匹配. */
function metricValue(label: string): string | null | undefined {
  const metrics = within(screen.getByLabelText("库存关键数量"));
  return metrics.getByText(label).nextElementSibling?.textContent;
}

beforeEach(() => {
  apiMocks.getInventoryHealth.mockResolvedValue(makeHealth());
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("sandbox 库存健康视图", () => {
  it("展示规则基线、全量摘要和同一商品叠加的问题标签", async () => {
    const health = makeHealth({
      rule_enabled: false,
      threshold: 7,
      summary: {
        total_executions: 3,
        reported_inventory: 2,
        unreported_inventory: 1,
        zero_stock: 1,
        active_stock_total: 18,
        at_or_below_threshold: 2,
        inventory_rule_paused: 1,
        manual_paused: 1,
      },
      items: [
        makeItem({
          sku: "SKU-LOW-ZERO",
          status: "paused",
          inventory_quantity: 0,
          paused_by_inventory: true,
          issues: ["zero_stock", "low_stock", "inventory_rule_paused"],
        }),
      ],
      total: 1,
    });
    apiMocks.getInventoryHealth.mockResolvedValue(health);

    render(<InventoryCenter onOpenExecutions={vi.fn()} />);

    const ruleState = await screen.findByLabelText("库存规则状态");
    expect(within(ruleState).getByText("已停用")).toBeInTheDocument();
    expect(within(ruleState).getByText("7")).toBeInTheDocument();
    expect(metricValue("执行任务")).toBe("3");
    expect(metricValue("可售库存合计")).toBe("18");
    expect(metricValue("零库存记录")).toBe("1");
    expect(metricValue("达到或低于阈值")).toBe("2");
    expect(metricValue("库存规则暂停")).toBe("1");
    expect(metricValue("人工暂停")).toBe("1");

    const row = (await screen.findByText("SKU-LOW-ZERO")).closest("tr");
    expect(row).not.toBeNull();
    expect(within(row as HTMLTableRowElement).getByText("零库存")).toBeInTheDocument();
    expect(within(row as HTMLTableRowElement).getByText("低库存")).toBeInTheDocument();
    expect(
      within(row as HTMLTableRowElement).getAllByText("库存规则暂停"),
    ).toHaveLength(2);
  });

  it("五种问题标签都作为服务端筛选参数发送, 并回到第一页", async () => {
    apiMocks.getInventoryHealth.mockResolvedValue(makeHealth({ items: [makeItem()], total: 1 }));
    render(<InventoryCenter onOpenExecutions={vi.fn()} />);
    await screen.findByText("SKU-001");

    const filters: Array<[string, string]> = [
      ["零库存", "zero_stock"],
      ["低库存", "low_stock"],
      ["未上报", "unreported_inventory"],
      ["规则暂停", "inventory_rule_paused"],
      ["人工暂停", "manual_paused"],
    ];
    for (const [label, issueFilter] of filters) {
      fireEvent.click(screen.getByRole("tab", { name: label }));
      await waitFor(() => {
        expect(apiMocks.getInventoryHealth).toHaveBeenLastCalledWith({
          issue_filter: issueFilter,
          limit: 20,
          offset: 0,
        });
      });
    }

    fireEvent.click(screen.getByRole("tab", { name: "全部" }));
    await waitFor(() => {
      expect(apiMocks.getInventoryHealth).toHaveBeenLastCalledWith({ limit: 20, offset: 0 });
    });
    expect(apiMocks.getInventoryHealth).toHaveBeenCalledTimes(7);
  });

  it("通过服务端分页读取下一页, 并可返回上一页", async () => {
    const firstPage = makeHealth({
      summary: { total_executions: 21 },
      items: [makeItem({ id: "execution-1", sku: "SKU-FIRST" })],
      total: 21,
    });
    const secondPage = makeHealth({
      summary: { total_executions: 21 },
      items: [makeItem({ id: "execution-21", sku: "SKU-LAST" })],
      total: 21,
      offset: 20,
    });
    apiMocks.getInventoryHealth.mockImplementation(
      async (query: { limit?: number; offset?: number }) =>
        (query.offset ?? 0) === 0 ? firstPage : secondPage,
    );
    render(<InventoryCenter onOpenExecutions={vi.fn()} />);
    await screen.findByText("SKU-FIRST");

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("SKU-LAST")).toBeInTheDocument();
    expect(apiMocks.getInventoryHealth).toHaveBeenNthCalledWith(2, { limit: 20, offset: 20 });
    expect(screen.getByText("第 21-21 条，共 21 条")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "上一页" }));
    expect(await screen.findByText("SKU-FIRST")).toBeInTheDocument();
    expect(apiMocks.getInventoryHealth).toHaveBeenNthCalledWith(3, { limit: 20, offset: 0 });
  });

  it("接口失败时显示中文错误, 刷新成功后恢复库存清单", async () => {
    apiMocks.getInventoryHealth
      .mockRejectedValueOnce(new Error("库存服务暂不可用"))
      .mockResolvedValueOnce(
        makeHealth({
          summary: { total_executions: 1, reported_inventory: 1 },
          items: [makeItem({ sku: "SKU-RECOVERED", inventory_quantity: 3 })],
          total: 1,
        }),
      );
    render(<InventoryCenter onOpenExecutions={vi.fn()} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("库存服务暂不可用");
    expect(screen.queryByText("还没有库存演练数据")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "刷新库存" }));
    expect(await screen.findByText("SKU-RECOVERED")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("空数据库说明下一步, 并可前往执行中心", async () => {
    const onOpenExecutions = vi.fn();
    render(<InventoryCenter onOpenExecutions={onOpenExecutions} />);

    expect(await screen.findByText("还没有库存演练数据")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "去执行中心演练库存规则" }));
    expect(onOpenExecutions).toHaveBeenCalledOnce();
  });

  it("数据库非空但当前筛选没有记录时只显示空筛选提示", async () => {
    apiMocks.getInventoryHealth.mockImplementation(
      async (query: { issue_filter?: string }) =>
        query.issue_filter
          ? makeHealth({ summary: { total_executions: 3 } })
          : makeHealth({
              summary: { total_executions: 3 },
              items: [makeItem({ sku: "SKU-HEALTHY" })],
              total: 1,
            }),
    );
    render(<InventoryCenter onOpenExecutions={vi.fn()} />);
    await screen.findByText("SKU-HEALTHY");

    fireEvent.click(screen.getByRole("tab", { name: "零库存" }));
    expect(await screen.findByText("当前筛选条件下没有待办记录")).toBeInTheDocument();
    expect(screen.queryByText("还没有库存演练数据")).toBeNull();
  });
});
