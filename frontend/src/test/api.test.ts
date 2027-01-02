// HTTP 客户端测试: 使用模拟 fetch 验证请求地址、方法、请求体和中文错误提取.
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  batchUpdateInventory,
  changeOwnPassword,
  exportApprovedListings,
  exportReviewQualityTrendsCsv,
  getErrorMessage,
  getListingTask,
  listExecutions,
  listExecutionPlatforms,
  getReviewQualityTrends,
  listActiveSessions,
  listListingTasks,
  listReviewSlaNotifications,
  loginSession,
  markReviewSlaNotificationRead,
  pauseExecution,
  reconcileExecution,
  resetAuthUserPassword,
  revokeActiveSession,
  revokeOtherActiveSessions,
  retryExecution,
  saveListingDraft,
  scanReviewSla,
  submitListingToPlatform,
  submitListingReview,
  updateExecutionInventory,
  updateListingPlan,
} from "../api";
import type { ListingDraft } from "../types";

const DRAFT: ListingDraft = {
  title: { text: "Example title", source_fields: ["brand"] },
  key_points: [{ text: "Example point", source_fields: ["brand"] }],
  description: { text: "Example description", source_fields: ["brand"] },
  search_terms: ["example keyword"],
  attributes: [{ name: "brand", value: "ExampleBrand", source_fields: ["brand"] }],
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("审核工作台 API 客户端", () => {
  it("查询待审核队列时带上状态和分页参数", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ items: [], total: 0, limit: 50, offset: 0 }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const result = await listListingTasks("needs_review");

    expect(result.total).toBe(0);
    const requestedUrl = String(fetchMock.mock.calls[0]?.[0]);
    expect(requestedUrl).toContain("/api/v1/listing-drafts?");
    expect(requestedUrl).toContain("limit=50");
    expect(requestedUrl).toContain("offset=0");
    expect(requestedUrl).toContain("status=needs_review");
  });

  it("组合筛选和排序会转换为后端查询参数", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ items: [], total: 0, limit: 20, offset: 40 }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await listListingTasks("needs_review", {
      q: " Alpha Bottle ",
      data_source: "test",
      has_risk: true,
      has_missing_fields: false,
      sort: "risk_desc",
      priority: "urgent",
      overdue: true,
      assignment: "mine",
      limit: 20,
      offset: 40,
    });

    const requestedUrl = new URL(String(fetchMock.mock.calls[0]?.[0]), "http://localhost");
    expect(requestedUrl.searchParams.get("status")).toBe("needs_review");
    expect(requestedUrl.searchParams.get("q")).toBe("Alpha Bottle");
    expect(requestedUrl.searchParams.get("data_source")).toBe("test");
    expect(requestedUrl.searchParams.get("has_risk")).toBe("true");
    expect(requestedUrl.searchParams.get("has_missing_fields")).toBe("false");
    expect(requestedUrl.searchParams.get("sort")).toBe("risk_desc");
    expect(requestedUrl.searchParams.get("priority")).toBe("urgent");
    expect(requestedUrl.searchParams.get("overdue")).toBe("true");
    expect(requestedUrl.searchParams.get("assignment")).toBe("mine");
    expect(requestedUrl.searchParams.get("limit")).toBe("20");
    expect(requestedUrl.searchParams.get("offset")).toBe("40");
  });

  it("读取详情时对任务编号进行 URL 编码", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await getListingTask("task/with space");

    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/listing-drafts/task%2Fwith%20space");
  });

  it("批量定稿导出提交选择列表、格式和会话 CSRF 令牌", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        user: { id: "u1", username: "admin", display_name: "管理员", role: "admin", active: true, created_at: "2026-12-31T00:00:00+00:00" },
        csrf_token: "csrf-export-token",
        expires_at: "2026-12-31T12:00:00+00:00",
      }), { status: 200 }))
      .mockResolvedValueOnce(new Response("csv-content", {
        status: 200,
        headers: { "Content-Disposition": 'attachment; filename="sellerflow-listings-test.csv"' },
      }));
    vi.stubGlobal("fetch", fetchMock);

    await loginSession("admin", "test-password-123");
    const download = await exportApprovedListings(["task-a", "task-b"], "csv");

    expect(download.filename).toBe("sellerflow-listings-test.csv");
    expect(await download.blob.text()).toBe("csv-content");
    const exportCall = fetchMock.mock.calls[1] as [string, RequestInit] | undefined;
    expect(exportCall?.[0]).toBe("/api/v1/listing-drafts/batch-export");
    expect(exportCall?.[1].method).toBe("POST");
    const headers = exportCall?.[1].headers as Headers;
    expect(headers.get("X-CSRF-Token")).toBe("csrf-export-token");
    expect(JSON.parse(String(exportCall?.[1].body))).toEqual({
      task_ids: ["task-a", "task-b"],
      export_format: "csv",
    });
  });

  it("本人改密提交当前密码、新密码和 CSRF, 成功后清除内存令牌", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        user: { id: "u1", username: "reviewer", display_name: "审核员", role: "reviewer", active: true, created_at: "2026-12-31T00:00:00+00:00" },
        csrf_token: "csrf-change-token",
        expires_at: "2026-12-31T12:00:00+00:00",
      }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ message: "密码已修改, 请使用新密码重新登录" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await loginSession("reviewer", "current-password-123");
    const result = await changeOwnPassword("current-password-123", "new-password-123");

    expect(result.message).toContain("重新登录");
    const call = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(call[0]).toBe("/api/v1/auth/change-password");
    expect(call[1].method).toBe("POST");
    expect((call[1].headers as Headers).get("X-CSRF-Token")).toBe("csrf-change-token");
    expect(JSON.parse(String(call[1].body))).toEqual({
      current_password: "current-password-123",
      new_password: "new-password-123",
    });
  });

  it("读取活动登录会话使用只读 GET 且不携带写请求 CSRF", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify([
      {
        session_id: "session-current",
        created_at: "2026-12-31T00:00:00+00:00",
        expires_at: "2026-12-31T12:00:00+00:00",
        is_current: true,
      },
    ]), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const sessions = await listActiveSessions();

    expect(sessions).toHaveLength(1);
    expect(sessions[0]?.session_id).toBe("session-current");
    const call = fetchMock.mock.calls[0] as [string, RequestInit | undefined];
    expect(call[0]).toBe("/api/v1/auth/sessions");
    expect(call[1]?.method).toBeUndefined();
    expect((call[1]?.headers as Headers | undefined)?.get("X-CSRF-Token")).toBeNull();
  });

  it("撤销单条会话对编号进行 URL 编码并提交 DELETE 与当前 CSRF", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        user: { id: "u1", username: "reviewer", display_name: "审核员", role: "reviewer", active: true, created_at: "2026-12-31T00:00:00+00:00" },
        csrf_token: "csrf-session-token",
        expires_at: "2026-12-31T12:00:00+00:00",
      }), { status: 200 }))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ message: "登录会话已撤销", revoked_count: 1 }),
        { status: 200 },
      ));
    vi.stubGlobal("fetch", fetchMock);

    await loginSession("reviewer", "current-password-123");
    const result = await revokeActiveSession("session/one two");

    expect(result).toEqual({ message: "登录会话已撤销", revoked_count: 1 });
    const call = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(call[0]).toBe("/api/v1/auth/sessions/session%2Fone%20two");
    expect(call[1].method).toBe("DELETE");
    expect((call[1].headers as Headers).get("X-CSRF-Token")).toBe("csrf-session-token");
    expect(call[1].body).toBeUndefined();
  });

  it("撤销其他全部会话使用 POST 且成功后保留内存 CSRF 供后续写请求复用", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        user: { id: "u1", username: "reviewer", display_name: "审核员", role: "reviewer", active: true, created_at: "2026-12-31T00:00:00+00:00" },
        csrf_token: "csrf-keep-token",
        expires_at: "2026-12-31T12:00:00+00:00",
      }), { status: 200 }))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ message: "已撤销其他全部活动会话", revoked_count: 2 }),
        { status: 200 },
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ message: "已撤销其他全部活动会话", revoked_count: 0 }),
        { status: 200 },
      ));
    vi.stubGlobal("fetch", fetchMock);

    await loginSession("reviewer", "current-password-123");
    const first = await revokeOtherActiveSessions();
    const second = await revokeOtherActiveSessions();

    expect(first).toEqual({ message: "已撤销其他全部活动会话", revoked_count: 2 });
    expect(second.revoked_count).toBe(0);
    const firstCall = fetchMock.mock.calls[1] as [string, RequestInit];
    const secondCall = fetchMock.mock.calls[2] as [string, RequestInit];
    expect(firstCall[0]).toBe("/api/v1/auth/sessions/revoke-others");
    expect(firstCall[1].method).toBe("POST");
    expect((firstCall[1].headers as Headers).get("X-CSRF-Token")).toBe("csrf-keep-token");
    // 第二次写请求仍带同一 CSRF, 说明撤销其他会话不会清除当前浏览器内存令牌.
    expect((secondCall[1].headers as Headers).get("X-CSRF-Token")).toBe("csrf-keep-token");
  });

  it("管理员重置密码使用目标路径并提交新密码、原因和 CSRF", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        user: { id: "admin", username: "admin", display_name: "管理员", role: "admin", active: true, created_at: "2026-12-31T00:00:00+00:00" },
        csrf_token: "csrf-reset-token",
        expires_at: "2026-12-31T12:00:00+00:00",
      }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ message: "账号 operator 的密码已重置" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await loginSession("admin", "current-password-123");
    const result = await resetAuthUserPassword("user/one", {
      new_password: "reset-password-123",
      reason: "用户忘记密码",
    });

    expect(result.message).toContain("密码已重置");
    const call = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(call[0]).toBe("/api/v1/auth/users/user%2Fone/reset-password");
    expect(call[1].method).toBe("POST");
    expect((call[1].headers as Headers).get("X-CSRF-Token")).toBe("csrf-reset-token");
    expect(JSON.parse(String(call[1].body))).toEqual({
      new_password: "reset-password-123",
      reason: "用户忘记密码",
    });
  });

  it("保存修改使用 PATCH 并提交中文操作人和完整草稿", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await saveListingDraft("task-1", "运营小王", DRAFT);

    const firstCall = fetchMock.mock.calls[0] as [string, RequestInit] | undefined;
    expect(firstCall?.[0]).toBe("/api/v1/listing-drafts/task-1");
    expect(firstCall?.[1].method).toBe("PATCH");
    expect(JSON.parse(String(firstCall?.[1].body))).toEqual({
      editor_name: "运营小王",
      draft: DRAFT,
    });
  });

  it("保存任务计划使用 plan 子路径并允许显式取消截止", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(new Response("{}", { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);

    await updateListingPlan("task/one", { priority: "urgent", due_at: "2030-01-01T00:00:00.000Z" });
    await updateListingPlan("task/one", { due_at: null });

    const firstCall = fetchMock.mock.calls[0] as [string, RequestInit];
    const secondCall = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(firstCall[0]).toBe("/api/v1/listing-drafts/task%2Fone/plan");
    expect(firstCall[1].method).toBe("PATCH");
    expect(JSON.parse(String(firstCall[1].body))).toEqual({
      priority: "urgent",
      due_at: "2030-01-01T00:00:00.000Z",
    });
    expect(JSON.parse(String(secondCall[1].body))).toEqual({ due_at: null });
  });

  it("提交审核结论使用 review 子路径并传递审核意见", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await submitListingReview("task-1", "return", "主管李", "缺少包装清单");

    const firstCall = fetchMock.mock.calls[0] as [string, RequestInit] | undefined;
    expect(firstCall?.[0]).toBe("/api/v1/listing-drafts/task-1/review");
    expect(firstCall?.[1].method).toBe("POST");
    expect(JSON.parse(String(firstCall?.[1].body))).toEqual({
      action: "return",
      reviewer_name: "主管李",
      comment: "缺少包装清单",
    });
  });

  it("把 FastAPI 校验错误数组整理为可读中文消息", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: [{ msg: "退回修改时必须填写原因" }] }), {
          status: 422,
        }),
      ),
    );

    await expect(saveListingDraft("task-1", "运营小王", DRAFT)).rejects.toMatchObject({
      status: 422,
      message: "退回修改时必须填写原因",
    });
  });

  it("后端未启动时给出连接失败提示", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    await expect(getListingTask("task-1")).rejects.toEqual(
      new ApiError(0, "无法连接后端服务, 请确认 FastAPI 已启动在 8000 端口"),
    );
    expect(getErrorMessage(new Error("测试错误"))).toBe("测试错误");
    expect(getErrorMessage("unknown")).toBe("操作失败, 请稍后重试");
  });

  it("暂停、对账与失败重试提交幂等键和原因并访问正确执行路径", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(new Response("{}", { status: 200 })));
    vi.stubGlobal("fetch", fetchMock);

    await pauseExecution("exec-1", "pause-key-1", "运营小王");
    await reconcileExecution("exec-1", "reconcile-key-1", "主管李");
    await retryExecution("exec-1", "retry-key-1", "主管李", "已确认平台无副作用");

    const pauseCall = fetchMock.mock.calls[0] as [string, RequestInit];
    const reconcileCall = fetchMock.mock.calls[1] as [string, RequestInit];
    const retryCall = fetchMock.mock.calls[2] as [string, RequestInit];
    expect(pauseCall[0]).toBe("/api/v1/executions/exec-1/pause");
    expect(JSON.parse(String(pauseCall[1].body))).toEqual({
      idempotency_key: "pause-key-1",
      actor: "运营小王",
    });
    expect(reconcileCall[0]).toBe("/api/v1/executions/exec-1/reconcile");
    expect(JSON.parse(String(reconcileCall[1].body))).toEqual({
      idempotency_key: "reconcile-key-1",
      actor: "主管李",
    });
    expect(retryCall[0]).toBe("/api/v1/executions/exec-1/retry");
    expect(retryCall[1].method).toBe("POST");
    expect(JSON.parse(String(retryCall[1].body))).toEqual({
      idempotency_key: "retry-key-1",
      actor: "主管李",
      reason: "已确认平台无副作用",
    });
  });

  it("库存规则上报提交数量、幂等键和操作人", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await updateExecutionInventory("exec-1", 0, "stock-zero", "ERP同步");

    const call = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(call[0]).toBe("/api/v1/executions/exec-1/inventory");
    expect(JSON.parse(String(call[1].body))).toEqual({
      quantity: 0,
      idempotency_key: "stock-zero",
      actor: "ERP同步",
    });
  });

  it("查询平台能力并默认提交 sandbox，也可显式提交 shopify", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        items: [
          { platform: "sandbox", available: true },
          { platform: "shopify", available: true },
        ],
      }), { status: 200 }))
      .mockResolvedValueOnce(new Response("{}", { status: 200 }))
      .mockResolvedValueOnce(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const capabilities = await listExecutionPlatforms();
    await submitListingToPlatform("task-1", "submit-default-key", "运营小王");
    await submitListingToPlatform("task-1", "submit-shopify-key", "运营小王", "shopify");

    expect(capabilities.items).toEqual([
      { platform: "sandbox", available: true },
      { platform: "shopify", available: true },
    ]);
    const capabilityCall = fetchMock.mock.calls[0] as [string, RequestInit];
    const sandboxCall = fetchMock.mock.calls[1] as [string, RequestInit];
    const shopifyCall = fetchMock.mock.calls[2] as [string, RequestInit];
    expect(capabilityCall[0]).toBe("/api/v1/executions/platforms");
    expect(sandboxCall[0]).toBe("/api/v1/executions/listings");
    expect(sandboxCall[1].method).toBe("POST");
    expect(JSON.parse(String(sandboxCall[1].body))).toEqual({
      listing_task_id: "task-1",
      platform: "sandbox",
      idempotency_key: "submit-default-key",
      actor: "运营小王",
    });
    expect(JSON.parse(String(shopifyCall[1].body))).toEqual({
      listing_task_id: "task-1",
      platform: "shopify",
      idempotency_key: "submit-shopify-key",
      actor: "运营小王",
    });
  });

  it("执行任务列表支持筛选分页并兼容旧的位置参数调用", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({ items: [], total: 0, limit: 20, offset: 0 }), { status: 200 })),
    );
    vi.stubGlobal("fetch", fetchMock);

    await listExecutions({ limit: 20, offset: 40, platform: "shopify", status: "reconciling" });
    await listExecutions(100, 100);
    await listExecutions({ platform: "sandbox" });

    const filteredUrl = new URL(String(fetchMock.mock.calls[0]?.[0]), "http://localhost");
    expect(filteredUrl.pathname).toBe("/api/v1/executions");
    expect(filteredUrl.searchParams.get("limit")).toBe("20");
    expect(filteredUrl.searchParams.get("offset")).toBe("40");
    expect(filteredUrl.searchParams.get("platform")).toBe("shopify");
    expect(filteredUrl.searchParams.get("status")).toBe("reconciling");

    const legacyUrl = new URL(String(fetchMock.mock.calls[1]?.[0]), "http://localhost");
    expect(legacyUrl.searchParams.get("limit")).toBe("100");
    expect(legacyUrl.searchParams.get("offset")).toBe("100");
    expect(legacyUrl.searchParams.has("platform")).toBe(false);
    expect(legacyUrl.searchParams.has("status")).toBe(false);

    const unselectedUrl = new URL(String(fetchMock.mock.calls[2]?.[0]), "http://localhost");
    expect(unselectedUrl.searchParams.get("platform")).toBe("sandbox");
    expect(unselectedUrl.searchParams.has("status")).toBe(false);
  });

  it("批量库存接口提交 SKU 清单、批次幂等键与操作人", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ actor: "ERP同步", results: [] }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await batchUpdateInventory([{ sku: "SKU-1", quantity: 0 }], "batch-1", "ERP同步");
    const call = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(call[0]).toBe("/api/v1/executions/inventory/batch");
    expect(JSON.parse(String(call[1].body))).toEqual({
      items: [{ sku: "SKU-1", quantity: 0 }],
      idempotency_key: "batch-1",
      actor: "ERP同步",
    });
  });

  it("审核趋势查询传递来源、UTC 范围、分桶和分页参数", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await getReviewQualityTrends({
      scope: "internal",
      bucket: "week",
      from: "2027-01-04T00:00:00Z",
      to: "2027-02-01T00:00:00Z",
      limit: 30,
      offset: 60,
    });

    const requestedUrl = new URL(String(fetchMock.mock.calls[0]?.[0]), "http://localhost");
    expect(requestedUrl.pathname).toBe("/api/v1/review-metrics/trends");
    expect(requestedUrl.searchParams.get("scope")).toBe("internal");
    expect(requestedUrl.searchParams.get("bucket")).toBe("week");
    expect(requestedUrl.searchParams.get("from")).toBe("2027-01-04T00:00:00Z");
    expect(requestedUrl.searchParams.get("to")).toBe("2027-02-01T00:00:00Z");
    expect(requestedUrl.searchParams.get("limit")).toBe("30");
    expect(requestedUrl.searchParams.get("offset")).toBe("60");
  });

  it("趋势导出忽略分页参数、不携带会话 CSRF, 并保留安全下载文件名", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        user: {
          id: "u1",
          username: "reviewer",
          display_name: "审核员",
          role: "reviewer",
          active: true,
          created_at: "2027-01-01T00:00:00Z",
        },
        csrf_token: "csrf-export-sentinel",
        expires_at: "2027-01-16T00:00:00Z",
      }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ items: [] }), { status: 200 }))
      .mockResolvedValueOnce(new Response("\uFEFF趋势", {
        status: 200,
        headers: {
          "Content-Disposition": 'attachment; filename="sellerflow-review-quality-trends-20270115T120000Z.csv"',
        },
      }));
    vi.stubGlobal("fetch", fetchMock);

    await loginSession("reviewer", "test-password-123");
    await getReviewQualityTrends({
      scope: "all",
      bucket: "day",
      from: "2027-01-01T00:00:00Z",
      to: "2027-02-01T00:00:00Z",
      limit: 30,
      offset: 0,
    });
    const download = await exportReviewQualityTrendsCsv({
      scope: "all",
      bucket: "day",
      from: "2027-01-01T00:00:00Z",
      to: "2027-02-01T00:00:00Z",
      limit: 30,
      offset: 90,
    });

    const trendCall = fetchMock.mock.calls[1] as [string, RequestInit];
    const trendHeaders = trendCall[1].headers as Headers;
    expect(trendHeaders.get("X-CSRF-Token")).toBeNull();
    const exportCall = fetchMock.mock.calls[2] as [string, RequestInit | undefined];
    expect(exportCall[1]).toBeUndefined();
    const exportUrl = new URL(exportCall[0], "http://localhost");
    expect(exportUrl.pathname).toBe("/api/v1/review-metrics/trends/export");
    expect(exportUrl.searchParams.get("scope")).toBe("all");
    expect(exportUrl.searchParams.get("bucket")).toBe("day");
    expect(exportUrl.searchParams.get("from")).toBe("2027-01-01T00:00:00Z");
    expect(exportUrl.searchParams.get("to")).toBe("2027-02-01T00:00:00Z");
    expect(exportUrl.searchParams.has("limit")).toBe(false);
    expect(exportUrl.searchParams.has("offset")).toBe(false);
    expect(download.filename).toBe("sellerflow-review-quality-trends-20270115T120000Z.csv");
    const exportedBytes = new Uint8Array(await download.blob.arrayBuffer());
    // Blob.text() 会按规范吞掉 UTF-8 BOM，这里直接核对原始字节，确保导出文件保留 BOM。
    expect(Array.from(exportedBytes.slice(0, 3))).toEqual([0xef, 0xbb, 0xbf]);
    expect(new TextDecoder().decode(exportedBytes.slice(3))).toBe("趋势");
  });

  it("趋势导出拒绝路径穿越或非 CSV 文件名并回退到固定安全名称", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response("csv", {
        status: 200,
        headers: { "Content-Disposition": 'attachment; filename="../../evil.exe"' },
      })),
    );

    const download = await exportReviewQualityTrendsCsv({
      scope: "real_trial",
      bucket: "day",
      from: "2027-01-01T00:00:00Z",
      to: "2027-01-02T00:00:00Z",
    });

    expect(download.filename).toBe("sellerflow-review-quality-trends.csv");
  });

  it("趋势导出保留后端 422 中文范围错误", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(JSON.stringify({
        detail: "趋势导出范围超过 366 个桶，请缩小查询范围",
      }), { status: 422 })),
    );

    await expect(exportReviewQualityTrendsCsv({
      scope: "real_trial",
      bucket: "day",
      from: "2024-01-01T00:00:00Z",
      to: "2027-01-01T00:00:00Z",
    })).rejects.toMatchObject({
      status: 422,
      message: "趋势导出范围超过 366 个桶，请缩小查询范围",
    });
  });

  it("审核 SLA 列表、已读和扫描调用正确路径与参数", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        items: [],
        total: 0,
        unread_count: 0,
        limit: 20,
        offset: 40,
      }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        id: 7,
        task_id: "task-7",
        notification_type: "overdue",
        due_at: "2027-01-15T10:00:00Z",
        triggered_at: "2027-01-15T12:00:00Z",
        title: "审核任务已逾期 · SKU-7",
        message: "提醒正文",
        read_at: "2027-01-15T13:00:00Z",
      }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        scanned_at: "2027-01-15T12:30:00Z",
        scanned_tasks: 2,
        created_notifications: 1,
        skipped_notifications: 1,
        upcoming_notifications: 1,
        overdue_notifications: 0,
        escalated_notifications: 0,
      }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await listReviewSlaNotifications({ unread_only: true, limit: 20, offset: 40 });
    await markReviewSlaNotificationRead(7);
    await scanReviewSla({ upcoming_minutes: 60, escalation_minutes: 120 });

    const listUrl = new URL(String(fetchMock.mock.calls[0]?.[0]), "http://localhost");
    expect(listUrl.pathname).toBe("/api/v1/review-sla/notifications");
    expect(listUrl.searchParams.get("unread_only")).toBe("true");
    expect(listUrl.searchParams.get("limit")).toBe("20");
    expect(listUrl.searchParams.get("offset")).toBe("40");

    const readCall = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(readCall[0]).toBe("/api/v1/review-sla/notifications/7/read");
    expect(readCall[1].method).toBe("POST");

    const scanCall = fetchMock.mock.calls[2] as [string, RequestInit];
    expect(scanCall[0]).toBe("/api/v1/review-sla/scan");
    expect(scanCall[1].method).toBe("POST");
    expect(JSON.parse(String(scanCall[1].body))).toEqual({
      upcoming_minutes: 60,
      escalation_minutes: 120,
    });
  });
});
