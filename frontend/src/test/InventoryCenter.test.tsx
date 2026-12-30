// 库存中心测试: 用模拟执行记录验证汇总口径、暂停来源、筛选、分页和失败恢复.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ExecutionDetail, ExecutionListResponse } from "../types";

const apiMocks = vi.hoisted(() => ({
  listExecutions: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return { ...actual, listExecutions: apiMocks.listExecutions };
});

import InventoryCenter from "../components/InventoryCenter";

/** 构造一条字段完整的 sandbox 执行记录, 单个测试只覆盖与场景有关的字段. */
function makeExecution(overrides: Partial<ExecutionDetail> = {}): ExecutionDetail {
  return {
    id: "execution-1",
    listing_task_id: "12345678-abcd-ef00-1234-567890abcdef",
    listing_version: 2,
    sku: "SKU-001",
    platform: "sandbox",
    external_id: "sandbox-SKU-001-1",
    status: "active",
    actor: "运营",
    last_error: null,
    inventory_quantity: null,
    paused_by_inventory: false,
    created_at: "2026-12-30T08:00:00+00:00",
    updated_at: "2026-12-30T09:00:00+00:00",
    actions: [],
    events: [],
    ...overrides,
  };
}

/** 按后端分页结构包装当前页记录, 便于验证页面是否按总数继续加载. */
function page(items: ExecutionDetail[], total = items.length, offset = 0): ExecutionListResponse {
  return { items, total, limit: 100, offset };
}

/** 读取指标卡上的真实数值, 避免页面中相同数字导致测试误匹配. */
function metricValue(label: string): string | null | undefined {
  const metrics = within(screen.getByLabelText("库存关键数量"));
  return metrics.getByText(label).nextElementSibling?.textContent;
}

beforeEach(() => {
  apiMocks.listExecutions.mockResolvedValue(page([]));
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("sandbox 库存中心", () => {
  it("按当前状态统计库存和暂停来源, 不把已恢复商品的旧标记算作自动暂停", async () => {
    const executions = [
      makeExecution({ id: "active-reported", sku: "SKU-ACTIVE", inventory_quantity: 12 }),
      makeExecution({
        id: "active-stale",
        sku: "SKU-STALE",
        inventory_quantity: 5,
        paused_by_inventory: true,
      }),
      makeExecution({ id: "unreported", sku: "SKU-UNREPORTED" }),
      makeExecution({
        id: "auto-paused",
        sku: "SKU-AUTO",
        status: "paused",
        inventory_quantity: 0,
        paused_by_inventory: true,
      }),
      makeExecution({
        id: "manual-paused",
        sku: "SKU-MANUAL",
        status: "paused",
        inventory_quantity: 25,
      }),
    ];
    apiMocks.listExecutions.mockResolvedValue(page(executions));

    render(<InventoryCenter onOpenExecutions={vi.fn()} />);

    expect(await screen.findByText("SKU-STALE")).toBeInTheDocument();
    expect(metricValue("已上报库存记录")).toBe("4");
    expect(metricValue("可售库存合计")).toBe("17");
    expect(metricValue("零库存记录")).toBe("1");
    expect(metricValue("库存规则暂停")).toBe("1");
    expect(metricValue("人工暂停")).toBe("1");

    const staleRow = screen.getByText("SKU-STALE").closest("tr");
    expect(staleRow).not.toBeNull();
    expect(within(staleRow as HTMLTableRowElement).getByText("非暂停")).toBeInTheDocument();
    expect(within(staleRow as HTMLTableRowElement).queryByText("库存规则暂停")).toBeNull();

    const autoPausedRow = screen.getByText("SKU-AUTO").closest("tr");
    expect(autoPausedRow).not.toBeNull();
    expect(
      within(autoPausedRow as HTMLTableRowElement).getByText("库存规则暂停"),
    ).toBeInTheDocument();
  });

  it("按可售、已暂停和未上报筛选清单", async () => {
    const executions = [
      makeExecution({ id: "active", sku: "SKU-ACTIVE", inventory_quantity: 8 }),
      makeExecution({
        id: "paused",
        sku: "SKU-PAUSED",
        status: "paused",
        inventory_quantity: 0,
        paused_by_inventory: true,
      }),
      makeExecution({ id: "unreported", sku: "SKU-UNREPORTED" }),
    ];
    apiMocks.listExecutions.mockResolvedValue(page(executions));
    render(<InventoryCenter onOpenExecutions={vi.fn()} />);
    await screen.findByText("SKU-ACTIVE");

    fireEvent.click(screen.getByRole("tab", { name: "未上报" }));
    expect(screen.getByText("SKU-UNREPORTED")).toBeInTheDocument();
    expect(screen.queryByText("SKU-ACTIVE")).toBeNull();

    fireEvent.click(screen.getByRole("tab", { name: "已暂停" }));
    expect(screen.getByText("SKU-PAUSED")).toBeInTheDocument();
    expect(screen.queryByText("SKU-UNREPORTED")).toBeNull();

    fireEvent.click(screen.getByRole("tab", { name: "可售" }));
    expect(screen.getByText("SKU-ACTIVE")).toBeInTheDocument();
    expect(screen.queryByText("SKU-PAUSED")).toBeNull();
  });

  it("总数超过一页时继续读取下一页, 不遗漏后续库存记录", async () => {
    const firstPage = Array.from({ length: 100 }, (_, index) =>
      makeExecution({ id: `exec-${index}`, sku: `SKU-${String(index).padStart(3, "0")}` }),
    );
    const lastItem = makeExecution({ id: "exec-100", sku: "SKU-LAST" });
    apiMocks.listExecutions
      .mockResolvedValueOnce(page(firstPage, 101))
      .mockResolvedValueOnce(page([lastItem], 101, 100));

    render(<InventoryCenter onOpenExecutions={vi.fn()} />);

    expect(await screen.findByText("SKU-LAST")).toBeInTheDocument();
    expect(apiMocks.listExecutions).toHaveBeenNthCalledWith(1, 100, 0);
    expect(apiMocks.listExecutions).toHaveBeenNthCalledWith(2, 100, 100);
    expect(metricValue("已上报库存记录")).toBe("0");
  });

  it("接口失败时显示中文错误, 刷新成功后恢复库存清单", async () => {
    apiMocks.listExecutions
      .mockRejectedValueOnce(new Error("库存服务暂不可用"))
      .mockResolvedValueOnce(page([makeExecution({ sku: "SKU-RECOVERED", inventory_quantity: 3 })]));
    render(<InventoryCenter onOpenExecutions={vi.fn()} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("库存服务暂不可用");
    expect(screen.queryByText("还没有库存演练数据")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "刷新库存" }));
    expect(await screen.findByText("SKU-RECOVERED")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("没有执行记录时说明下一步, 并可前往执行中心", async () => {
    const onOpenExecutions = vi.fn();
    render(<InventoryCenter onOpenExecutions={onOpenExecutions} />);

    expect(await screen.findByText("还没有库存演练数据")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "去执行中心演练库存规则" }));
    expect(onOpenExecutions).toHaveBeenCalledOnce();
  });
});
