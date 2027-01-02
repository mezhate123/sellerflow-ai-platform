// 统一封装与 FastAPI 后端的 HTTP 交互, 页面组件不直接拼接请求地址.
import type {
  ActiveSession,
  AuditCsvDownload,
  AuditEventListResponse,
  AuditEventQuery,
  AuthSession,
  CreateTaskInput,
  BatchImportItem,
  BatchImportResponse,
  DraftEditRequest,
  ExecutionActionRequest,
  ExecutionDetail,
  ExecutionListResponse,
  ExecutionPlatform,
  ExecutionPlatformListResponse,
  ExecutionStatus,
  InventoryBatchItem,
  InventoryBatchResponse,
  InventoryHealthQuery,
  InventoryHealthResponse,
  InventoryRuleHistory,
  InventoryRuleUpdateRequest,
  ListingDraft,
  ListingExportDownload,
  ListingExportFormat,
  ListingTaskDetail,
  ListingTaskListOptions,
  ListingTaskListResponse,
  TaskPlanUpdateRequest,
  TaskSourceRevisionRequest,
  ListingVersionDetail,
  ListingVersionHistoryResponse,
  ReviewAction,
  ReviewDecisionRequest,
  RetryExecutionRequest,
  SubmitListingRequest,
  TaskStatus,
  AuthUser,
  PasswordMutationResponse,
  UserCreateInput,
  UserPasswordResetInput,
  UserUpdateInput,
  ReviewMetricsScope,
  ReviewMetricsSummary,
  ReviewQualityTrendQuery,
  ReviewQualityTrendResponse,
  ReviewSlaNotificationListResponse,
  ReviewSlaNotificationRecord,
  ReviewSlaScanRequest,
  ReviewSlaScanResponse,
  RuleFeedbackDecision,
  RuleFeedbackItem,
  RuleFeedbackKind,
  RuleFeedbackListResponse,
  PersonalWorkSummary,
  IssueResolution,
  IssueAccuracyFeedbackRecord,
  MissedIssueCategory,
  FeedbackSection,
  SessionMutationResponse,
} from "./types";

// 开发环境默认为空字符串, 请求 /api 会由 Vite 代理到 FastAPI; 部署时可用环境变量指定后端地址.
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

// CSRF 令牌只保存在页面内存; 刷新后通过 HttpOnly 会话向同源后端重新读取.
let csrfToken: string | null = null;

/** 登录、会话恢复或注销时同步内存中的 CSRF 令牌. */
function rememberCsrfToken(session: AuthSession | null): void {
  csrfToken = session?.csrf_token ?? null;
}

/** 后端返回非 2xx 状态码或网络不可用时抛出的可读错误. */
export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** 从后端错误响应中提取中文 detail, 兼容 FastAPI 默认的数组型校验错误. */
function extractErrorDetail(payload: unknown, fallback: string): string {
  if (typeof payload === "object" && payload !== null && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === "string") {
      return detail;
    }
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => {
          if (typeof item === "object" && item !== null && "msg" in item) {
            const message = (item as { msg: unknown }).msg;
            return typeof message === "string" ? message : "";
          }
          return "";
        })
        .filter((message) => message.length > 0);
      if (messages.length > 0) {
        return messages.join("; ");
      }
    }
  }
  return fallback;
}

/** 发送 JSON 请求, 统一处理网络错误、HTTP 错误和空响应. */
async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json; charset=utf-8");
  }
  if (
    init.method !== undefined
    && ["POST", "PUT", "PATCH", "DELETE"].includes(init.method.toUpperCase())
    && csrfToken !== null
  ) {
    headers.set("X-CSRF-Token", csrfToken);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "无法连接后端服务, 请确认 FastAPI 已启动在 8000 端口");
  }

  const rawBody = await response.text();
  let payload: unknown = null;
  if (rawBody.length > 0) {
    try {
      payload = JSON.parse(rawBody) as unknown;
    } catch {
      // 非 JSON 响应在错误分支中统一显示为可读提示, 不把整段 HTML 暴露给运营.
      payload = null;
    }
  }

  if (!response.ok) {
    throw new ApiError(
      response.status,
      extractErrorDetail(payload, `请求失败 (HTTP ${response.status})`),
    );
  }
  return payload as T;
}

/** 生成一份新草稿并保存为待审核任务. */
export function createListingTask(input: CreateTaskInput): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>("/api/v1/listing-drafts", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/** 批量生成审核任务; 单条失败由 results 返回, 已成功任务不会回滚. */
export function batchCreateListingTasks(items: BatchImportItem[]): Promise<BatchImportResponse> {
  return request<BatchImportResponse>("/api/v1/listing-drafts/batch", {
    method: "POST",
    body: JSON.stringify({ items }),
  });
}

/** 按状态查询审核队列, status 为空时返回全部任务. */
export function listListingTasks(
  status: TaskStatus | null,
  options: ListingTaskListOptions = {},
): Promise<ListingTaskListResponse> {
  const search = new URLSearchParams({
    limit: String(options.limit ?? 50),
    offset: String(options.offset ?? 0),
  });
  if (status !== null) {
    search.set("status", status);
  }
  const query = options.q?.trim();
  if (query) {
    search.set("q", query);
  }
  if (options.data_source) {
    search.set("data_source", options.data_source);
  }
  if (options.has_risk !== undefined) {
    search.set("has_risk", String(options.has_risk));
  }
  if (options.has_missing_fields !== undefined) {
    search.set("has_missing_fields", String(options.has_missing_fields));
  }
  if (options.sort) {
    search.set("sort", options.sort);
  }
  if (options.assignment && options.assignment !== "any") {
    search.set("assignment", options.assignment);
  }
  if (options.priority) {
    search.set("priority", options.priority);
  }
  if (options.overdue !== undefined) {
    search.set("overdue", String(options.overdue));
  }
  return request<ListingTaskListResponse>(`/api/v1/listing-drafts?${search.toString()}`);
}

/** 读取单个任务的当前草稿、AI 原稿、检查报告和操作历史. */
export function getListingTask(taskId: string): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(`/api/v1/listing-drafts/${encodeURIComponent(taskId)}`);
}

/** 读取任务的全部不可变版本和每版关联事件, 用于多轮修订时间线. */
export function listListingVersions(taskId: string): Promise<ListingVersionHistoryResponse> {
  return request<ListingVersionHistoryResponse>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/versions`,
  );
}

/** 读取一个指定历史版本用于字段级对照. */
export function getListingVersion(taskId: string, version: number): Promise<ListingVersionDetail> {
  return request<ListingVersionDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/versions/${version}`,
  );
}

/** 把一个历史版本恢复为新的待审核草稿, 原历史版本保持不变. */
export function restoreListingVersion(
  taskId: string,
  version: number,
  reason: string,
): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/versions/${version}/restore`,
    { method: "POST", body: JSON.stringify({ reason }) },
  );
}

/** 从已批准定稿发起新的待审核修订任务, 原定稿保持不变. */
export function createListingRevision(
  taskId: string,
  reason: string,
  newSku: string | null,
): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/revisions`,
    { method: "POST", body: JSON.stringify({ reason, new_sku: newSku }) },
  );
}

/** 用修正或补充后的商品资料派生新的待审核任务, 原任务和来源资料保持不变. */
export function createListingSourceRevision(
  taskId: string,
  input: TaskSourceRevisionRequest,
): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/source-revisions`,
    { method: "POST", body: JSON.stringify(input) },
  );
}

/** 保存运营修改, 后端会追加新版本并重新计算风险提示. */
export function saveListingDraft(
  taskId: string,
  editorName: string,
  draft: ListingDraft,
): Promise<ListingTaskDetail> {
  const body: DraftEditRequest = { editor_name: editorName, draft };
  return request<ListingTaskDetail>(`/api/v1/listing-drafts/${encodeURIComponent(taskId)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

/** 提交通过或退回结论, 后端会记录审核人、时间、意见和最终版本. */
export function submitListingReview(
  taskId: string,
  action: ReviewAction,
  reviewerName: string,
  comment: string,
): Promise<ListingTaskDetail> {
  const body: ReviewDecisionRequest = {
    action,
    reviewer_name: reviewerName,
    comment,
  };
  return request<ListingTaskDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/review`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

/** 将已退回任务重新打开修订; 原因由服务端与可信操作人一起写入操作历史. */
export function reopenListingTask(taskId: string, reason: string): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/reopen`,
    { method: "POST", body: JSON.stringify({ reason }) },
  );
}

/** 分配、认领或取消任务负责人; 目标用户由后端按角色校验. */
export function assignListingTask(
  taskId: string,
  assigneeUserId: string | null,
  reason: string,
): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/assignment`,
    { method: "PUT", body: JSON.stringify({ assignee_user_id: assigneeUserId, reason }) },
  );
}

/** 修改任务优先级或截止时间; 省略字段保持不变, due_at=null 取消截止. */
export function updateListingPlan(
  taskId: string,
  input: TaskPlanUpdateRequest,
): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/plan`,
    { method: "PATCH", body: JSON.stringify(input) },
  );
}

/** 新增任务跟进备注; 正文中的 @username 由后端解析并通知启用账号. */
export function addListingComment(taskId: string, body: string): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(`/api/v1/listing-drafts/${encodeURIComponent(taskId)}/comments`, {
    method: "POST", body: JSON.stringify({ body }),
  });
}

/** 将一条跟进备注标记为已解决, 可附带处理结论. */
export function resolveListingComment(taskId: string, commentId: number, note: string): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(`/api/v1/listing-drafts/${encodeURIComponent(taskId)}/comments/${commentId}/resolve`, {
    method: "POST", body: JSON.stringify({ note }),
  });
}

/** 下载已批准定稿的交接文件, 保留后端文件名和中文失败原因. */
export async function exportApprovedListing(
  taskId: string,
  format: ListingExportFormat,
): Promise<ListingExportDownload> {
  let response: Response;
  try {
    response = await fetch(
      `${API_BASE_URL}/api/v1/listing-drafts/${encodeURIComponent(taskId)}/export?format=${format}`,
    );
  } catch {
    throw new ApiError(0, "无法连接后端服务, 请确认 FastAPI 已启动");
  }
  if (!response.ok) {
    const rawBody = await response.text();
    let payload: unknown = null;
    try {
      payload = JSON.parse(rawBody) as unknown;
    } catch {
      // 非 JSON 错误正文不直接展示, 统一回退到含状态码的中文提示.
      payload = null;
    }
    throw new ApiError(
      response.status,
      extractErrorDetail(payload, `定稿导出失败 (HTTP ${response.status})`),
    );
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const fallbackExtension = format === "json" ? "json" : "csv";
  const filename =
    /filename="([^"]+)"/.exec(disposition)?.[1] ?? `sellerflow-listing.${fallbackExtension}`;
  return { blob: await response.blob(), filename };
}

/** 批量下载多个已批准定稿; POST 只携带选择列表, 后端不修改任务. */
export async function exportApprovedListings(
  taskIds: string[],
  format: ListingExportFormat,
): Promise<ListingExportDownload> {
  const headers = new Headers({ "Content-Type": "application/json; charset=utf-8" });
  if (csrfToken !== null) {
    headers.set("X-CSRF-Token", csrfToken);
  }
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}/api/v1/listing-drafts/batch-export`, {
      method: "POST",
      headers,
      body: JSON.stringify({ task_ids: taskIds, export_format: format }),
    });
  } catch {
    throw new ApiError(0, "无法连接后端服务, 请确认 FastAPI 已启动");
  }
  if (!response.ok) {
    const rawBody = await response.text();
    let payload: unknown = null;
    try {
      payload = JSON.parse(rawBody) as unknown;
    } catch {
      // 非 JSON 错误正文只回退到含状态码的统一提示.
      payload = null;
    }
    throw new ApiError(
      response.status,
      extractErrorDetail(payload, `批量定稿导出失败 (HTTP ${response.status})`),
    );
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const fallbackExtension = format === "json" ? "json" : "csv";
  const filename =
    /filename="([^"]+)"/.exec(disposition)?.[1] ?? `sellerflow-listings.${fallbackExtension}`;
  return { blob: await response.blob(), filename };
}

/** 把 unknown 异常转换为页面可以显示的中文消息. */
export function getErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "操作失败, 请稍后重试";
}

/** 执行任务列表的可选筛选与分页条件; 省略筛选时不向后端发送空参数. */
export interface ExecutionListOptions {
  limit?: number;
  offset?: number;
  platform?: ExecutionPlatform;
  status?: ExecutionStatus;
}

/** 查询平台执行任务列表, 同时兼容旧的 limit/offset 位置参数调用. */
export function listExecutions(limit?: number, offset?: number): Promise<ExecutionListResponse>;
export function listExecutions(options?: ExecutionListOptions): Promise<ExecutionListResponse>;
export function listExecutions(
  limitOrOptions: number | ExecutionListOptions = 50,
  offset = 0,
): Promise<ExecutionListResponse> {
  let limit = 50;
  let pageOffset = 0;
  let platform: ExecutionPlatform | undefined;
  let status: ExecutionStatus | undefined;
  if (typeof limitOrOptions === "number") {
    limit = limitOrOptions;
    pageOffset = offset;
  } else {
    limit = limitOrOptions.limit ?? 50;
    pageOffset = limitOrOptions.offset ?? 0;
    platform = limitOrOptions.platform;
    status = limitOrOptions.status;
  }
  const search = new URLSearchParams({ limit: String(limit), offset: String(pageOffset) });
  if (platform) {
    search.set("platform", platform);
  }
  if (status) {
    search.set("status", status);
  }
  return request<ExecutionListResponse>(`/api/v1/executions?${search.toString()}`);
}

/** 查询当前进程已装配的平台能力, 仅返回平台标识和是否可用. */
export function listExecutionPlatforms(): Promise<ExecutionPlatformListResponse> {
  return request<ExecutionPlatformListResponse>("/api/v1/executions/platforms");
}

/** 查询库存健康全量摘要和当前问题分页, 避免前端逐页汇总执行记录. */
export function getInventoryHealth(
  query: InventoryHealthQuery = {},
): Promise<InventoryHealthResponse> {
  const search = new URLSearchParams({
    limit: String(query.limit ?? 20),
    offset: String(query.offset ?? 0),
  });
  if (query.issue_filter) {
    search.set("issue_filter", query.issue_filter);
  }
  return request<InventoryHealthResponse>(`/api/v1/inventory-health?${search.toString()}`);
}

/** 将已批准草稿提交到指定平台, 幂等键用于安全重试; 默认保持 sandbox 兼容. */
export function submitListingToPlatform(
  listingTaskId: string,
  idempotencyKey: string,
  actor: string,
  platform: ExecutionPlatform = "sandbox",
): Promise<ExecutionDetail> {
  const body: SubmitListingRequest = {
    listing_task_id: listingTaskId,
    platform,
    idempotency_key: idempotencyKey,
    actor,
  };
  return request<ExecutionDetail>("/api/v1/executions/listings", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** 对执行任务发送暂停、恢复或对账动作. */
function executeAction(
  executionId: string,
  action: "pause" | "resume" | "reconcile",
  idempotencyKey: string,
  actor: string,
): Promise<ExecutionDetail> {
  const body: ExecutionActionRequest = { idempotency_key: idempotencyKey, actor };
  return request<ExecutionDetail>(
    `/api/v1/executions/${encodeURIComponent(executionId)}/${action}`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

/** 幂等暂停指定平台执行任务. */
export function pauseExecution(executionId: string, key: string, actor: string): Promise<ExecutionDetail> {
  return executeAction(executionId, "pause", key, actor);
}

/** 幂等恢复指定平台执行任务. */
export function resumeExecution(executionId: string, key: string, actor: string): Promise<ExecutionDetail> {
  return executeAction(executionId, "resume", key, actor);
}

/** 对未知平台结果执行读回对账. */
export function reconcileExecution(executionId: string, key: string, actor: string): Promise<ExecutionDetail> {
  return executeAction(executionId, "reconcile", key, actor);
}

/** 重试平台已明确拒绝且未产生副作用的动作; 原因随新动作和审计一起保存. */
export function retryExecution(
  executionId: string,
  key: string,
  actor: string,
  reason: string,
): Promise<ExecutionDetail> {
  const body: RetryExecutionRequest = { idempotency_key: key, actor, reason };
  return request<ExecutionDetail>(
    `/api/v1/executions/${encodeURIComponent(executionId)}/retry`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

/** 上报库存事实并执行确定性上下架规则. */
export function updateExecutionInventory(
  executionId: string,
  quantity: number,
  idempotencyKey: string,
  actor: string,
): Promise<ExecutionDetail> {
  return request<ExecutionDetail>(
    `/api/v1/executions/${encodeURIComponent(executionId)}/inventory`,
    {
      method: "POST",
      body: JSON.stringify({
        quantity,
        idempotency_key: idempotencyKey,
        actor,
      }),
    },
  );
}

/** 批量上报 ERP/仓库库存清单并获取每个 SKU 的规则决策. */
export function batchUpdateInventory(
  items: InventoryBatchItem[],
  idempotencyKey: string,
  actor: string,
): Promise<InventoryBatchResponse> {
  return request<InventoryBatchResponse>("/api/v1/executions/inventory/batch", {
    method: "POST",
    body: JSON.stringify({ items, idempotency_key: idempotencyKey, actor }),
  });
}

/** 把审计筛选条件转换为查询参数, 省略空字段以保持导出与查询完全一致. */
function buildAuditSearch(query: AuditEventQuery): URLSearchParams {
  const search = new URLSearchParams();
  if (query.domain !== undefined) { search.set("domain", query.domain); }
  if (query.event_type !== undefined) { search.set("event_type", query.event_type); }
  if (query.actor !== undefined) { search.set("actor", query.actor); }
  if (query.q !== undefined) { search.set("q", query.q); }
  if (query.occurred_from !== undefined) { search.set("occurred_from", query.occurred_from); }
  if (query.occurred_to !== undefined) { search.set("occurred_to", query.occurred_to); }
  if (query.limit !== undefined) { search.set("limit", String(query.limit)); }
  if (query.offset !== undefined) { search.set("offset", String(query.offset)); }
  return search;
}

/** 跨审核、执行和库存领域分页检索只读审计事件. */
export function listAuditEvents(query: AuditEventQuery = {}): Promise<AuditEventListResponse> {
  const search = buildAuditSearch(query);
  return request<AuditEventListResponse>(`/api/v1/audit-events?${search.toString()}`);
}

/** 按当前筛选导出 CSV, 并保留后端中文错误供页面提示. */
export async function exportAuditEventsCsv(query: AuditEventQuery): Promise<AuditCsvDownload> {
  const search = buildAuditSearch(query);
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}/api/v1/audit-events/export?${search.toString()}`);
  } catch {
    throw new ApiError(0, "无法连接后端服务, 请确认 FastAPI 已启动在 8000 端口");
  }
  if (!response.ok) {
    const rawBody = await response.text();
    let payload: unknown = null;
    try {
      payload = JSON.parse(rawBody) as unknown;
    } catch {
      // 非 JSON 错误正文不直接展示, 统一使用不会泄露内部信息的 HTTP 提示.
      payload = null;
    }
    throw new ApiError(
      response.status,
      extractErrorDetail(payload, `导出失败 (HTTP ${response.status})`),
    );
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const filename = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "sellerflow-audit-events.csv";
  return { blob: await response.blob(), filename };
}

/** 读取 sandbox 低库存规则的当前版本和不可变历史. */
export function getInventoryRule(): Promise<InventoryRuleHistory> {
  return request<InventoryRuleHistory>("/api/v1/inventory-rules/sandbox-low-stock-pause");
}

/** 基于预期版本追加规则配置, 幂等键允许网络失败后安全复用请求. */
export function updateInventoryRule(
  body: InventoryRuleUpdateRequest,
): Promise<InventoryRuleHistory> {
  return request<InventoryRuleHistory>("/api/v1/inventory-rules/sandbox-low-stock-pause", {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

/** 使用本地账号登录; 后端通过 HttpOnly Cookie 保存会话, 前端只在内存保留 CSRF 令牌. */
export async function loginSession(username: string, password: string): Promise<AuthSession> {
  const session = await request<AuthSession>("/api/v1/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  rememberCsrfToken(session);
  return session;
}

/** 读取浏览器已有登录会话; 未登录时抛出 401 中文错误供登录门禁处理. */
export async function getAuthSession(): Promise<AuthSession> {
  const session = await request<AuthSession>("/api/v1/auth/session");
  rememberCsrfToken(session);
  return session;
}

/** 注销服务端会话并立即清除页面内存中的 CSRF 令牌. */
export async function logoutSession(): Promise<void> {
  await request<null>("/api/v1/auth/logout", { method: "POST" });
  rememberCsrfToken(null);
}

/** 验证当前密码后修改本人密码; 成功后撤销全部会话并清除页面内存中的 CSRF 令牌. */
export async function changeOwnPassword(
  currentPassword: string,
  newPassword: string,
): Promise<PasswordMutationResponse> {
  const result = await request<PasswordMutationResponse>("/api/v1/auth/change-password", {
    method: "POST",
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });
  rememberCsrfToken(null);
  return result;
}

/** 读取当前账号的活动会话; 响应只包含公开编号、时间和当前标记. */
export function listActiveSessions(): Promise<ActiveSession[]> {
  return request<ActiveSession[]>("/api/v1/auth/sessions");
}

/** 撤销本人的一条其他会话; 写请求自动携带内存 CSRF, 当前会话令牌保持不变. */
export function revokeActiveSession(sessionId: string): Promise<SessionMutationResponse> {
  return request<SessionMutationResponse>(
    `/api/v1/auth/sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
  );
}

/** 撤销本人除当前浏览器外的全部会话; 幂等返回本次实际撤销数量. */
export function revokeOtherActiveSessions(): Promise<SessionMutationResponse> {
  return request<SessionMutationResponse>("/api/v1/auth/sessions/revoke-others", {
    method: "POST",
  });
}

/** 管理员查询本地账号; 后端仍会拒绝非管理员调用. */
export function listAuthUsers(): Promise<AuthUser[]> {
  return request<AuthUser[]>("/api/v1/auth/users");
}

/** 管理员创建账号, 密码只随本次 HTTPS/本地请求发送. */
export function createAuthUser(input: UserCreateInput): Promise<AuthUser> {
  return request<AuthUser>("/api/v1/auth/users", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/** 管理员调整账号角色、显示名或启停状态. */
export function updateAuthUser(userId: string, input: UserUpdateInput): Promise<AuthUser> {
  return request<AuthUser>(`/api/v1/auth/users/${encodeURIComponent(userId)}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

/** 管理员为其他账号重置密码; 响应只返回结果说明, 不回显新密码或历史凭据. */
export function resetAuthUserPassword(
  userId: string,
  input: UserPasswordResetInput,
): Promise<PasswordMutationResponse> {
  return request<PasswordMutationResponse>(
    `/api/v1/auth/users/${encodeURIComponent(userId)}/reset-password`,
    { method: "POST", body: JSON.stringify(input) },
  );
}

/** 按来源范围读取审核周期、编辑率和明确反馈指标；默认严格统计真实试用. */
export function getReviewMetrics(
  scope: ReviewMetricsScope = "real_trial",
): Promise<ReviewMetricsSummary> {
  const search = new URLSearchParams({ scope });
  return request<ReviewMetricsSummary>(`/api/v1/review-metrics/summary?${search.toString()}`);
}

/** 组装趋势查询与导出共享的 UTC 范围和来源参数. */
function buildReviewTrendSearch(
  query: ReviewQualityTrendQuery,
  includePagination: boolean,
): URLSearchParams {
  const search = new URLSearchParams({
    scope: query.scope,
    bucket: query.bucket,
    from: query.from,
    to: query.to,
  });
  if (includePagination) {
    if (query.limit !== undefined) {
      search.set("limit", String(query.limit));
    }
    if (query.offset !== undefined) {
      search.set("offset", String(query.offset));
    }
  }
  return search;
}

/** 读取指定来源、UTC 时间范围和分桶粒度的分页审核质量趋势. */
export function getReviewQualityTrends(
  query: ReviewQualityTrendQuery,
): Promise<ReviewQualityTrendResponse> {
  const search = buildReviewTrendSearch(query, true);
  return request<ReviewQualityTrendResponse>(
    `/api/v1/review-metrics/trends?${search.toString()}`,
  );
}

/** 从响应头提取安全的 ASCII CSV 文件名, 防止路径分隔符或控制字符进入下载属性. */
function safeCsvFilename(disposition: string, fallback: string): string {
  const candidate = /filename="([^"]*)"/i.exec(disposition)?.[1] ?? "";
  const leaf = candidate.split(/[\\/]/).pop() ?? "";
  const cleaned = leaf
    .replace(/[^A-Za-z0-9._-]/g, "")
    .replace(/^\.+/, "")
    .trim()
    .slice(0, 180);
  return /^[A-Za-z0-9][A-Za-z0-9._-]*\.csv$/i.test(cleaned) ? cleaned : fallback;
}

/** 导出完整查询范围的趋势 CSV; 不发送分页参数, 422 错误保留后端中文原因. */
export async function exportReviewQualityTrendsCsv(
  query: ReviewQualityTrendQuery,
): Promise<AuditCsvDownload> {
  const search = buildReviewTrendSearch(query, false);
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}/api/v1/review-metrics/trends/export?${search.toString()}`);
  } catch {
    throw new ApiError(0, "无法连接后端服务, 请确认 FastAPI 已启动在 8000 端口");
  }
  if (!response.ok) {
    const rawBody = await response.text();
    let payload: unknown = null;
    try {
      payload = JSON.parse(rawBody) as unknown;
    } catch {
      // 非 JSON 错误正文不直接展示, 统一使用不会泄露内部信息的 HTTP 提示.
      payload = null;
    }
    throw new ApiError(
      response.status,
      extractErrorDetail(payload, `趋势导出失败 (HTTP ${response.status})`),
    );
  }
  return {
    blob: await response.blob(),
    filename: safeCsvFilename(
      response.headers.get("Content-Disposition") ?? "",
      "sellerflow-review-quality-trends.csv",
    ),
  };
}

/** 分页读取当前登录用户自己的审核 SLA 站内提醒. */
export function listReviewSlaNotifications(
  options: { unread_only?: boolean; limit?: number; offset?: number } = {},
): Promise<ReviewSlaNotificationListResponse> {
  const search = new URLSearchParams();
  if (options.unread_only !== undefined) {
    search.set("unread_only", String(options.unread_only));
  }
  if (options.limit !== undefined) {
    search.set("limit", String(options.limit));
  }
  if (options.offset !== undefined) {
    search.set("offset", String(options.offset));
  }
  const queryString = search.toString();
  const query = queryString.length > 0 ? `?${queryString}` : "";
  return request<ReviewSlaNotificationListResponse>(`/api/v1/review-sla/notifications${query}`);
}

/** 幂等标记当前用户的一条 SLA 提醒为已读; 归属由后端会话校验. */
export function markReviewSlaNotificationRead(
  notificationId: number,
): Promise<ReviewSlaNotificationRecord> {
  return request<ReviewSlaNotificationRecord>(
    `/api/v1/review-sla/notifications/${encodeURIComponent(String(notificationId))}/read`,
    { method: "POST" },
  );
}

/** 管理员触发幂等 SLA 扫描, 不修改任务状态或草稿版本. */
export function scanReviewSla(input: ReviewSlaScanRequest): Promise<ReviewSlaScanResponse> {
  return request<ReviewSlaScanResponse>("/api/v1/review-sla/scan", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/** 读取当前登录用户的分配任务、未解决 @ 提醒和未分配待审核数量. */
export function getMyWork(): Promise<PersonalWorkSummary> {
  return request<PersonalWorkSummary>("/api/v1/listing-drafts/workbench/my-work");
}

/** 审核人处理当前版本的一条问题, 后端使用认证身份记录并重新评估审批门禁. */
export function resolveListingIssue(
  taskId: string,
  issueId: string,
  decision: IssueResolution["decision"],
  reason: string,
): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/issues/${encodeURIComponent(issueId)}`,
    { method: "PUT", body: JSON.stringify({ decision, reason }) },
  );
}

/** 反馈当前版本的一条检查问题是有效问题还是误报, 不改变审批门禁. */
export function submitIssueAccuracyFeedback(
  taskId: string,
  issueId: string,
  classification: IssueAccuracyFeedbackRecord["classification"],
  note: string,
): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/feedback/issues`,
    { method: "POST", body: JSON.stringify({ issue_id: issueId, classification, note }) },
  );
}

/** 记录现有规则没有发现的疑似漏报, 供后续逐条分析并增加回归测试. */
export function reportMissedListingIssue(
  taskId: string,
  input: {
    category: MissedIssueCategory;
    section: FeedbackSection;
    excerpt: string;
    note: string;
  },
): Promise<ListingTaskDetail> {
  return request<ListingTaskDetail>(
    `/api/v1/listing-drafts/${encodeURIComponent(taskId)}/feedback/missed`,
    { method: "POST", body: JSON.stringify(input) },
  );
}

/** 读取跨任务的规则反馈队列; 默认只返回尚未处置的线索. */
export function listRuleFeedback(
  status: "open" | "triaged" | "all" = "open",
  limit = 20,
  offset = 0,
): Promise<RuleFeedbackListResponse> {
  const search = new URLSearchParams({
    status,
    limit: String(limit),
    offset: String(offset),
  });
  return request<RuleFeedbackListResponse>(`/api/v1/rule-feedback?${search.toString()}`);
}

/** 管理员记录反馈是否纳入规则评估; 服务端用登录身份覆盖操作人并追加审计. */
export function triageRuleFeedback(
  feedbackKind: RuleFeedbackKind,
  feedbackId: number,
  decision: RuleFeedbackDecision,
  note: string,
): Promise<RuleFeedbackItem> {
  return request<RuleFeedbackItem>(
    `/api/v1/rule-feedback/${encodeURIComponent(feedbackKind)}/${feedbackId}/dispositions`,
    { method: "POST", body: JSON.stringify({ decision, note }) },
  );
}
