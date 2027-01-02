// 独立审计中心测试: 验证统一检索、筛选、分页、导出和失败恢复均调用后端审计接口.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AuditEvent, AuditEventListResponse } from "../types";

const apiMocks = vi.hoisted(() => ({
  listAuditEvents: vi.fn(),
  exportAuditEventsCsv: vi.fn(),
}));

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return {
    ...actual,
    listAuditEvents: apiMocks.listAuditEvents,
    exportAuditEventsCsv: apiMocks.exportAuditEventsCsv,
  };
});

import AuditCenter from "../components/AuditCenter";

const REVIEW_EVENT: AuditEvent = {
  id: "review:1",
  domain: "review",
  event_type: "created",
  actor: "audit-fake-model",
  occurred_at: "2026-12-30T10:00:00+00:00",
  resource_type: "listing_task",
  resource_id: "task-12345678",
  listing_task_id: "task-12345678",
  resource_name: "审计测试保温杯",
  sku: "AUDIT-BTL-001",
  external_id: null,
  version: 1,
  quantity: null,
  summary: "创建审核任务",
  detail: null,
};

const INVENTORY_EVENT: AuditEvent = {
  id: "inventory:2",
  domain: "inventory",
  event_type: "inventory_reported",
  actor: "ERP同步",
  occurred_at: "2026-12-30T10:05:00+00:00",
  resource_type: "platform_execution",
  resource_id: "execution-12345678",
  listing_task_id: "task-12345678",
  resource_name: "审计测试保温杯",
  sku: "AUDIT-BTL-001",
  external_id: "sandbox-AUDIT-1",
  version: null,
  quantity: 0,
  summary: "上报库存",
  detail: "库存数量: 0",
};

/** 按统一响应结构包装当前页审计事件. */
function page(
  items: AuditEvent[],
  total = items.length,
  offset = 0,
): AuditEventListResponse {
  return { items, total, limit: 25, offset };
}

beforeEach(() => {
  apiMocks.listAuditEvents.mockResolvedValue(page([INVENTORY_EVENT, REVIEW_EVENT]));
  apiMocks.exportAuditEventsCsv.mockResolvedValue({
    blob: new Blob(["audit"], { type: "text/csv" }),
    filename: "sellerflow-audit-events.csv",
  });
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => "blob:audit-test"),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: vi.fn(),
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe("独立审计中心", () => {
  it("加载统一审计事件并展示领域、资源、数量与后端总数", async () => {
    const onOpenDomain = vi.fn();
    render(<AuditCenter onOpenDomain={onOpenDomain} />);

    expect(await screen.findByText("创建审核任务", { selector: "strong" })).toBeInTheDocument();
    expect(apiMocks.listAuditEvents).toHaveBeenCalledWith({ limit: 25, offset: 0 });
    expect(screen.getByText("共 2 条 · 当前 1–2")).toBeInTheDocument();
    const inventoryRow = screen.getByText("ERP同步").closest("tr");
    expect(inventoryRow).not.toBeNull();
    expect(within(inventoryRow as HTMLTableRowElement).getByText("库存数量: 0")).toBeInTheDocument();
    expect(within(inventoryRow as HTMLTableRowElement).getByText("数量 0")).toBeInTheDocument();

    fireEvent.click(within(inventoryRow as HTMLTableRowElement).getByRole("button", { name: "去库存中心" }));
    expect(onOpenDomain).toHaveBeenCalledWith("inventory");
  });

  it("把领域、事件、操作人和关键词组合成同一次后端查询", async () => {
    render(<AuditCenter onOpenDomain={vi.fn()} />);
    await screen.findByText("共 2 条 · 当前 1–2");

    fireEvent.change(screen.getByLabelText("业务领域"), { target: { value: "review" } });
    fireEvent.change(screen.getByLabelText("事件类型"), { target: { value: "approved" } });
    fireEvent.change(screen.getByLabelText("操作人包含"), { target: { value: " 审核主管 " } });
    fireEvent.change(screen.getByLabelText("全文关键词"), { target: { value: " 同意定稿 " } });
    fireEvent.click(screen.getByRole("button", { name: "应用筛选" }));

    await waitFor(() => {
      expect(apiMocks.listAuditEvents).toHaveBeenLastCalledWith({
        domain: "review",
        event_type: "approved",
        actor: "审核主管",
        q: "同意定稿",
        limit: 25,
        offset: 0,
      });
    });
  });

  it("认证领域筛选提供会话撤销事件并组合为后端查询", async () => {
    render(<AuditCenter onOpenDomain={vi.fn()} />);
    await screen.findByText("共 2 条 · 当前 1–2");

    fireEvent.change(screen.getByLabelText("业务领域"), { target: { value: "auth" } });
    const eventSelect = screen.getByLabelText("事件类型");
    expect(within(eventSelect).getByRole("option", { name: "撤销登录会话" })).toBeInTheDocument();
    expect(
      within(eventSelect).getByRole("option", { name: "撤销其他登录会话" }),
    ).toBeInTheDocument();

    fireEvent.change(eventSelect, { target: { value: "other_sessions_revoked" } });
    fireEvent.click(screen.getByRole("button", { name: "应用筛选" }));

    await waitFor(() => {
      expect(apiMocks.listAuditEvents).toHaveBeenLastCalledWith({
        domain: "auth",
        event_type: "other_sessions_revoked",
        limit: 25,
        offset: 0,
      });
    });
  });

  it("按后端总数分页并在下一页请求新的偏移量", async () => {
    const firstPage = Array.from({ length: 25 }, (_, index) => ({
      ...REVIEW_EVENT,
      id: `review:${index + 1}`,
      resource_id: `task-${index + 1}`,
      resource_name: `商品 ${index + 1}`,
    }));
    apiMocks.listAuditEvents.mockImplementation(
      async (query: { offset?: number }) => page(query.offset === 25 ? [INVENTORY_EVENT] : firstPage, 26, query.offset ?? 0),
    );
    render(<AuditCenter onOpenDomain={vi.fn()} />);
    await screen.findByText("共 26 条 · 当前 1–25");

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));

    await waitFor(() => {
      expect(apiMocks.listAuditEvents).toHaveBeenLastCalledWith({ limit: 25, offset: 25 });
    });
    expect(await screen.findByText("共 26 条 · 当前 26–26")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
  });

  it("导出使用已应用筛选并触发浏览器下载", async () => {
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    render(<AuditCenter onOpenDomain={vi.fn()} />);
    await screen.findByText("共 2 条 · 当前 1–2");

    fireEvent.click(screen.getByRole("button", { name: "导出 CSV" }));

    await waitFor(() => expect(apiMocks.exportAuditEventsCsv).toHaveBeenCalledWith({}));
    expect(await screen.findByRole("status", { name: "" })).toHaveTextContent("CSV 已生成");
    expect(clickSpy).toHaveBeenCalledOnce();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:audit-test");
  });

  it("没有事件时显示空状态, 接口失败后可通过刷新恢复", async () => {
    apiMocks.listAuditEvents
      .mockResolvedValueOnce(page([]))
      .mockRejectedValueOnce(new Error("审计查询暂不可用"))
      .mockResolvedValueOnce(page([REVIEW_EVENT]));
    render(<AuditCenter onOpenDomain={vi.fn()} />);

    expect(await screen.findByText("没有符合条件的审计事件")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "刷新审计" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("审计查询暂不可用");

    fireEvent.click(screen.getByRole("button", { name: "刷新审计" }));
    expect(await screen.findByText("创建审核任务", { selector: "strong" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
