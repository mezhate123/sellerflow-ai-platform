// 这些类型与 FastAPI 返回的 JSON 字段保持一一对应, 前端不重命名后端字段.

export type TargetMarketplace = "amazon_us";
export type ListingDataSource =
  | "real_trial"
  | "constructed_sample"
  | "test"
  | "legacy_unclassified";
export type TaskStatus = "needs_review" | "approved" | "returned";
export type ListingTaskPriority = "low" | "normal" | "high" | "urgent";
export type ReviewAction = "approve" | "return";
export type ListingExportFormat = "json" | "csv";
export type ListingTaskSort =
  | "updated_desc"
  | "updated_asc"
  | "risk_desc"
  | "missing_desc"
  | "due_asc"
  | "priority_desc";
export type ReviewEventType =
  | "created"
  | "draft_edited"
  | "approved"
  | "returned"
  | "reopened"
  | "assigned"
  | "unassigned"
  | "plan_updated";

export interface GroundedText {
  /** 草稿文案, 例如英文标题或一条卖点. */
  text: string;
  /** 支持该文案的商品事实字段名列表. */
  source_fields: string[];
}

export interface DraftAttribute {
  /** 属性名称, 例如 material. */
  name: string;
  /** 属性值, 例如 304 stainless steel. */
  value: string;
  /** 支持该属性的商品事实字段名列表. */
  source_fields: string[];
}

export interface ListingDraft {
  /** 英文商品标题. */
  title: GroundedText;
  /** 一至五条英文卖点. */
  key_points: GroundedText[];
  /** 英文商品描述. */
  description: GroundedText;
  /** 搜索关键词建议. */
  search_terms: string[];
  /** 结构化属性建议. */
  attributes: DraftAttribute[];
}

export interface ListingFact {
  /** 规范化后的字段名. */
  field: string;
  /** 从原文提取的事实值. */
  value: string;
  /** 必须在原始资料中逐字找到的原文依据. */
  evidence: string;
}

export interface RiskFinding {
  /** 风险规则编码. */
  code: string;
  /** 命中的英文表达. */
  phrase: string;
  /** 出现位置, 例如 title 或 description. */
  section: string;
  /** 返回给运营的中文解释. */
  message: string;
  severity?: "blocking" | "warning";
}

export interface ReviewIssue {
  /** 当前版本内稳定的问题编号. */
  id: string;
  category: "missing_field" | "risk_claim";
  rule_code: string;
  severity: "blocking" | "warning";
  section: string;
  excerpt: string | null;
  message: string;
  suggestion: string;
}

export interface IssueResolution {
  issue_id: string;
  version: number;
  decision: "accepted_risk" | "not_applicable";
  reason: string;
  actor: string;
  resolved_at: string;
}

export interface IssueAccuracyFeedbackRecord {
  /** 反馈记录编号, 同一问题多次复核会留下不同编号. */
  id: number;
  issue_id: string;
  version: number;
  /** 有效问题或误报; 只用于评估规则, 不直接解除审批门禁. */
  classification: "confirmed" | "false_positive";
  note: string;
  actor: string;
  recorded_at: string;
  /** 管理员对这条反馈的最新处置; 未处置时为空. */
  latest_disposition?: RuleFeedbackDispositionRecord | null;
}

export type MissedIssueCategory = "missing_field" | "risk_claim" | "other";
export type FeedbackSection =
  | "source"
  | "facts"
  | "title"
  | "key_points"
  | "description"
  | "search_terms"
  | "attributes"
  | "other";

export interface MissedIssueReportRecord {
  /** 漏报记录编号, 用于区分同一任务的不同反馈. */
  id: number;
  version: number;
  category: MissedIssueCategory;
  section: FeedbackSection;
  excerpt: string | null;
  note: string;
  actor: string;
  reported_at: string;
  /** 管理员对这条漏报线索的最新处置; 历史记录仍保留在审计中. */
  latest_disposition?: RuleFeedbackDispositionRecord | null;
}

export type RuleFeedbackKind = "issue_accuracy" | "missed_issue";
export type RuleFeedbackDecision = "accepted" | "rejected";

export interface RuleFeedbackDispositionRecord {
  /** 处置记录编号; 同一线索改判会追加新编号而不是覆盖旧记录. */
  id: number;
  feedback_kind: RuleFeedbackKind;
  feedback_id: number;
  task_version: number;
  decision: RuleFeedbackDecision;
  note: string;
  actor: string;
  recorded_at: string;
}

export interface RuleFeedbackItem {
  /** 跨任务队列中的有效/误报判断或疑似漏报. */
  feedback_kind: RuleFeedbackKind;
  feedback_id: number;
  task_id: string;
  sku: string;
  product_name: string;
  data_source: ListingDataSource;
  trial_cohort: string | null;
  version: number;
  submitted_by: string;
  submitted_at: string;
  issue_id: string | null;
  classification: "confirmed" | "false_positive" | null;
  category: MissedIssueCategory | null;
  section: string | null;
  excerpt: string | null;
  note: string;
  latest_disposition: RuleFeedbackDispositionRecord | null;
}

export interface RuleFeedbackListResponse {
  items: RuleFeedbackItem[];
  total: number;
  open_count: number;
  triaged_count: number;
  limit: number;
  offset: number;
}

export interface ReviewReport {
  /** 尚未提取到的通用核心字段. */
  missing_fields: string[];
  /** 命中的风险表达列表. */
  risk_findings: RiskFinding[];
  /** 统一的可处理问题列表; 旧服务未返回时由兼容逻辑从缺失/风险字段补出. */
  issues?: ReviewIssue[];
  /** 第一版永远为 true, 不允许自动通过. */
  requires_human_review: boolean;
}

export interface ProductSource {
  sku: string;
  product_name: string;
  source_text: string;
  target_marketplace: TargetMarketplace;
  /** 资料真实来源; 旧任务迁移后为历史未分类. */
  data_source: ListingDataSource;
  /** 只有真实试用任务才带批次名. */
  trial_cohort: string | null;
}

export interface CreateTaskInput {
  sku: string;
  product_name: string;
  source_text: string;
  target_marketplace: TargetMarketplace;
  /** 新任务必须明确选择真实试用、构造样例或测试. */
  data_source: Exclude<ListingDataSource, "legacy_unclassified">;
  /** 真实试用批次; 构造样例和测试为 null. */
  trial_cohort: string | null;
}

export interface BatchImportItem {
  sku: string;
  product_name: string;
  source_text: string;
  target_marketplace: TargetMarketplace;
  data_source: Exclude<ListingDataSource, "legacy_unclassified">;
  trial_cohort: string | null;
}

export interface BatchImportResult {
  index: number;
  sku: string;
  status: "created" | "failed";
  task_id: string | null;
  error: string | null;
}

export interface BatchImportResponse {
  total: number;
  created_count: number;
  failed_count: number;
  results: BatchImportResult[];
}

export interface ReviewAuditEvent {
  id: number;
  event_type: ReviewEventType;
  actor: string;
  version: number;
  occurred_at: string;
  comment: string | null;
  changed_fields: string[];
  /** 人工保存若从历史版本恢复, 记录来源版本; 普通保存为空. */
  restored_from_version?: number | null;
  assignee_user_id?: string | null;
  assignee_name?: string | null;
  old_priority?: ListingTaskPriority | null;
  new_priority?: ListingTaskPriority | null;
  old_due_at?: string | null;
  new_due_at?: string | null;
  revision_of_task_id?: string | null;
  revision_of_version?: number | null;
  /** 区分已批准定稿复制修订与商品资料更新派生, 旧事件为空. */
  revision_kind?: "approved_final" | "source_update" | null;
}

/** 用更新后的商品资料派生新任务时提交的请求体. */
export interface TaskSourceRevisionRequest {
  reason: string;
  product_name: string;
  source_text: string;
  new_sku: string | null;
}

export interface ListingTaskSummary {
  id: string;
  sku: string;
  product_name: string;
  target_marketplace: TargetMarketplace;
  data_source: ListingDataSource;
  trial_cohort: string | null;
  assigned_reviewer_id: string | null;
  assigned_reviewer_name: string | null;
  assigned_at: string | null;
  status: TaskStatus;
  priority: ListingTaskPriority;
  due_at: string | null;
  /** 服务端按当前 UTC 时间计算, 前端不自行判断逾期. */
  is_overdue: boolean;
  generator_model: string;
  current_version: number;
  missing_fields: string[];
  risk_finding_count: number;
  reviewer_name: string | null;
  reviewed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ListingTaskDetail {
  id: string;
  sku: string;
  product_name: string;
  target_marketplace: TargetMarketplace;
  data_source: ListingDataSource;
  trial_cohort: string | null;
  assigned_reviewer_id: string | null;
  assigned_reviewer_name: string | null;
  assigned_at: string | null;
  assigned_by: string | null;
  status: TaskStatus;
  priority: ListingTaskPriority;
  due_at: string | null;
  /** 服务端统一计算; 已批准定稿结束 SLA. */
  is_overdue: boolean;
  generator_model: string;
  current_version: number;
  approved_version: number | null;
  source: ProductSource;
  facts: ListingFact[];
  draft: ListingDraft;
  review: ReviewReport;
  original_draft: ListingDraft;
  original_review: ReviewReport;
  reviewer_name: string | null;
  reviewed_at: string | null;
  review_comment: string | null;
  created_at: string;
  updated_at: string;
  issue_resolutions?: IssueResolution[];
  /** 当前版本各检查问题的准确性反馈, 按时间正序返回. */
  issue_accuracy_feedback?: IssueAccuracyFeedbackRecord[];
  /** 该任务积累的疑似漏报记录. */
  missed_issue_reports?: MissedIssueReportRecord[];
  comments?: TaskCommentRecord[];
  history: ReviewAuditEvent[];
}

export interface TaskCommentMention { user_id: string; username: string; display_name: string; }

export interface TaskCommentRecord {
  id: number; task_id: string; version: number; author_id: string; author_name: string; body: string;
  mentions: TaskCommentMention[]; created_at: string; resolved_at: string | null;
  resolved_by_id: string | null; resolved_by_name: string | null; resolution_note: string | null;
}

export interface ListingVersionSummary {
  /** 从 1 开始递增的不可变草稿版本. */
  version: number;
  author_type: "ai" | "human";
  author_name: string;
  created_at: string;
  /** 该版本上发生的创建、修改、审核或重开事件. */
  events: ReviewAuditEvent[];
}

export interface ListingVersionHistoryResponse {
  task_id: string;
  current_version: number;
  approved_version: number | null;
  versions: ListingVersionSummary[];
}

export interface ListingVersionDetail {
  task_id: string;
  version: number;
  author_type: "ai" | "human";
  author_name: string;
  created_at: string;
  facts: ListingFact[];
  draft: ListingDraft;
  review: ReviewReport;
}

export interface ListingExportDownload {
  /** 定稿交接文件内容. */
  blob: Blob;
  /** 后端提供的安全文件名. */
  filename: string;
}

export interface ListingTaskListResponse {
  items: ListingTaskSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface ListingTaskListOptions {
  /** SKU 或商品名称搜索词. */
  q?: string;
  data_source?: ListingDataSource;
  has_risk?: boolean;
  has_missing_fields?: boolean;
  sort?: ListingTaskSort;
  assignment?: "any" | "mine" | "unassigned";
  priority?: ListingTaskPriority;
  overdue?: boolean;
  limit?: number;
  offset?: number;
}

export interface PersonalWorkTask {
  task_id: string;
  sku: string;
  product_name: string;
  status: TaskStatus;
  priority: ListingTaskPriority;
  due_at: string | null;
  is_overdue: boolean;
  current_version: number;
  updated_at: string;
}
export interface PersonalWorkMention { task_id: string; sku: string; product_name: string; comment_id: number; author_name: string; body: string; version: number; created_at: string; }
export interface PersonalWorkSummary {
  assigned_tasks: PersonalWorkTask[];
  unresolved_mentions: PersonalWorkMention[];
  unassigned_pending_tasks: number;
  overdue_tasks: number;
  urgent_tasks: number;
}

export interface TaskPlanUpdateRequest {
  priority?: ListingTaskPriority;
  /** 省略表示不改, 显式 null 表示取消截止时间. */
  due_at?: string | null;
}

export interface DraftEditRequest {
  editor_name: string;
  draft: ListingDraft;
}

export interface ReviewDecisionRequest {
  action: ReviewAction;
  reviewer_name: string;
  comment: string;
}

// 平台执行中心使用的状态与后端 /api/v1/executions 返回字段保持一致.
export type ExecutionPlatform = "sandbox" | "shopify";

export type ExecutionStatus =
  | "submitting"
  | "active"
  | "pausing"
  | "paused"
  | "resuming"
  | "reconciling"
  | "failed";
export type ExecutionActionType = "submit_listing" | "pause_listing" | "resume_listing" | "reconcile";
export type ExecutionActionStatus = "pending" | "succeeded" | "failed" | "unknown";

export interface ExecutionAuditEvent {
  /** 自增审计事件编号. */
  id: number;
  /** 后端稳定事件类型. */
  event_type: string;
  /** 触发动作的操作人或系统. */
  actor: string;
  occurred_at: string;
  detail: string | null;
}

export interface ExecutionActionRecord {
  id: string;
  action_type: ExecutionActionType;
  idempotency_key: string;
  status: ExecutionActionStatus;
  actor: string;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExecutionDetail {
  id: string;
  listing_task_id: string;
  listing_version: number;
  sku: string;
  platform: ExecutionPlatform;
  external_id: string | null;
  status: ExecutionStatus;
  actor: string;
  last_error: string | null;
  /** 服务端只对已确认无平台副作用的失败动作返回值, 未知结果必须对账. */
  retryable_action?: ExecutionActionType | null;
  /** 最近一次库存上报值, 尚未上报时为 null. */
  inventory_quantity: number | null;
  /** 当前暂停是否由库存规则触发, 人工暂停为 false. */
  paused_by_inventory: boolean;
  created_at: string;
  updated_at: string;
  actions: ExecutionActionRecord[];
  events: ExecutionAuditEvent[];
}

export interface ExecutionListResponse {
  items: ExecutionDetail[];
  total: number;
  limit: number;
  offset: number;
}

/** 当前进程是否显式装配了某个平台连接器, 不包含店铺或凭据信息. */
export interface ExecutionPlatformCapability {
  platform: ExecutionPlatform;
  available: boolean;
}

/** 平台能力查询响应, 前端据此决定可选平台, 不自行猜测后端装配状态. */
export interface ExecutionPlatformListResponse {
  items: ExecutionPlatformCapability[];
}

/** 发布前确定性预检的稳定问题代码, 与后端枚举一一对应. */
export type ExecutionPreflightIssueCode =
  | "listing_task_not_found"
  | "listing_task_not_approved"
  | "approved_version_not_current"
  | "effective_execution_exists"
  | "platform_unavailable"
  | "approved_payload_invalid";

/** 单条只读预检问题; 页面仍会丢弃后端文案并改用固定中文映射. */
export interface ExecutionPreflightIssue {
  code: ExecutionPreflightIssueCode;
  message: string;
}

/** 按请求顺序返回的单个审核任务预检结论. */
export interface ExecutionPreflightItem {
  listing_task_id: string;
  submittable: boolean;
  issues: ExecutionPreflightIssue[];
}

/** 发布前预检响应, 不包含商品原文、事实依据或平台适配器细节. */
export interface ExecutionPreflightResponse {
  platform: ExecutionPlatform;
  submittable: boolean;
  items: ExecutionPreflightItem[];
}

/** 前端清洗后的问题代码; 未知代码统一折叠为不可识别的阻断项. */
export type SafeExecutionPreflightIssueCode =
  | ExecutionPreflightIssueCode
  | "unknown_preflight_issue";

/** 供页面展示的安全预检问题, 原因只能来自前端固定映射. */
export interface SafeExecutionPreflightIssue {
  code: SafeExecutionPreflightIssueCode;
  message: string;
}

/** 供页面使用的单条安全预检结论. */
export interface SafeExecutionPreflightItem {
  listing_task_id: string;
  submittable: boolean;
  issues: SafeExecutionPreflightIssue[];
}

/** 经前端协议校验和文案清洗后的预检结果. */
export interface SafeExecutionPreflightResult {
  platform: ExecutionPlatform;
  submittable: boolean;
  items: SafeExecutionPreflightItem[];
}

export interface SubmitListingRequest {
  listing_task_id: string;
  platform: ExecutionPlatform;
  idempotency_key: string;
  actor: string;
}

export interface ExecutionActionRequest {
  idempotency_key: string;
  actor: string;
}

export interface RetryExecutionRequest extends ExecutionActionRequest {
  /** 说明为什么确认可以安全重试, 将随新动作进入审计. */
  reason: string;
}

export interface InventoryBatchItem {
  sku: string;
  quantity: number;
}

export interface InventoryBatchResult {
  sku: string;
  quantity: number;
  decision: "auto_paused" | "auto_resumed" | "unchanged" | "skipped";
  execution_id: string | null;
  execution_status: ExecutionStatus | null;
  message: string;
}

export interface InventoryBatchResponse {
  actor: string;
  results: InventoryBatchResult[];
}

/** 库存健康清单中的确定性问题标签, 与后端枚举保持稳定映射. */
export type InventoryHealthIssue =
  | "zero_stock"
  | "low_stock"
  | "unreported_inventory"
  | "inventory_rule_paused"
  | "manual_paused";

/** 全量库存健康摘要, 不随问题筛选或分页改变. */
export interface InventoryHealthSummary {
  total_executions: number;
  reported_inventory: number;
  unreported_inventory: number;
  zero_stock: number;
  active_stock_total: number;
  at_or_below_threshold: number;
  inventory_rule_paused: number;
  manual_paused: number;
}

/** 补货待办列表项, 仅包含后端公开白名单字段. */
export interface InventoryHealthItem {
  id: string;
  listing_task_id: string;
  listing_version: number;
  sku: string;
  platform: string;
  external_id: string | null;
  status: ExecutionStatus;
  inventory_quantity: number | null;
  paused_by_inventory: boolean;
  updated_at: string;
  issues: InventoryHealthIssue[];
}

/** 库存健康接口响应, 同时包含规则基线、全量摘要与筛选后的当前页. */
export interface InventoryHealthResponse {
  rule_enabled: boolean;
  threshold: number;
  summary: InventoryHealthSummary;
  items: InventoryHealthItem[];
  total: number;
  limit: number;
  offset: number;
}

/** 库存健康查询参数; 省略问题标签表示查看全部执行记录. */
export interface InventoryHealthQuery {
  issue_filter?: InventoryHealthIssue;
  limit?: number;
  offset?: number;
}

// 独立审计中心使用的跨领域事件字段, 与后端 /api/v1/audit-events 保持一致.
export type AuditDomain = "review" | "execution" | "inventory" | "rules" | "auth";

export interface AuditEvent {
  /** 跨领域稳定编号, 例如 inventory:12. */
  id: string;
  domain: AuditDomain;
  event_type: string;
  actor: string;
  occurred_at: string;
  resource_type: "listing_task" | "platform_execution" | "inventory_rule" | "auth_account";
  resource_id: string;
  listing_task_id: string | null;
  resource_name: string;
  sku: string | null;
  external_id: string | null;
  version: number | null;
  quantity: number | null;
  summary: string;
  detail: string | null;
}

export interface AuditEventQuery {
  /** 业务领域, 不传时检索全部来源. */
  domain?: AuditDomain;
  event_type?: string;
  actor?: string;
  q?: string;
  /** ISO 时间, 浏览器会把本地 datetime-local 转为 UTC. */
  occurred_from?: string;
  occurred_to?: string;
  limit?: number;
  offset?: number;
}

export interface AuditEventListResponse {
  items: AuditEvent[];
  total: number;
  limit: number;
  offset: number;
}

export interface AuditCsvDownload {
  blob: Blob;
  filename: string;
}

// sandbox 库存规则配置及不可变版本历史, 与 /api/v1/inventory-rules 保持一致.
export interface InventoryRuleConfig {
  rule_key: string;
  scope: "sandbox_inventory";
  version: number;
  enabled: boolean;
  threshold: number;
  actor: string;
  reason: string;
  updated_at: string;
}

export interface InventoryRuleHistory {
  current: InventoryRuleConfig;
  history: InventoryRuleConfig[];
}

export interface InventoryRuleUpdateRequest {
  expected_version: number;
  enabled: boolean;
  threshold: number;
  actor: string;
  reason: string;
  idempotency_key: string;
}

// 登录账号只包含后端公开身份字段, 永远不包含密码哈希或会话令牌.
export type UserRole = "admin" | "reviewer" | "operator" | "auditor";

export interface AuthUser {
  id: string;
  username: string;
  display_name: string;
  role: UserRole;
  active: boolean;
  created_at: string;
}

export interface AuthSession {
  user: AuthUser;
  /** 仅保存在页面内存并随写请求发送, 不写入浏览器本地存储. */
  csrf_token: string;
  expires_at: string;
}

export interface UserCreateInput {
  username: string;
  display_name: string;
  password: string;
  role: UserRole;
}

export interface UserUpdateInput {
  display_name?: string;
  role?: UserRole;
  active?: boolean;
}

export interface PasswordMutationResponse {
  /** 后端成功结果说明; 不包含密码、哈希、令牌或会话材料. */
  message: string;
}

export interface UserPasswordResetInput {
  new_password: string;
  reason: string;
}

export type ReviewMetricsScope = "real_trial" | "internal" | "all";

export interface TaskSourceCounts {
  /** 当前数据库全部任务数, 不随 scope 改变. */
  total: number;
  real_trial: number;
  constructed_sample: number;
  test: number;
  legacy_unclassified: number;
}

// 审核指标的数值只统计 scope 范围内的任务; 默认严格使用真实试用.
export interface ReviewMetricsSummary {
  generated_at: string;
  scope: ReviewMetricsScope;
  recorded_tasks_by_source: TaskSourceCounts;
  total_tasks: number;
  pending_tasks: number;
  approved_tasks: number;
  returned_tasks: number;
  closed_tasks: number;
  average_cycle_seconds: number | null;
  human_edited_tasks: number;
  human_edited_task_rate: number;
  human_versions: number;
  average_human_saves_per_task: number;
  draft_edit_events: number;
  average_changed_fields_per_edit: number | null;
  tasks_with_risk_findings: number;
  tasks_with_missing_fields: number;
  /** 已由审核人明确判断为有效或误报的问题数. */
  issue_classifications: number;
  confirmed_issues: number;
  false_positive_issues: number;
  /** 尚无明确反馈时为 null, 避免把零样本显示成 0% 误报率. */
  false_positive_rate: number | null;
  missed_issue_reports: number;
  tasks_with_missed_issues: number;
}

/** 审核质量趋势的分桶粒度；周桶始终从周一 00:00 UTC 开始. */
export type ReviewQualityBucket = "day" | "week";

/** 单个趋势桶是否存在可聚合样本，避免前端把缺数据解释成业务结果. */
export type ReviewQualitySampleStatus = "has_samples" | "no_samples";

/** 趋势查询条件，时间沿用后端 from 含边界、to 不含边界的 UTC ISO 语义. */
export interface ReviewQualityTrendQuery {
  scope: ReviewMetricsScope;
  bucket: ReviewQualityBucket;
  from: string;
  to: string;
  limit?: number;
  offset?: number;
}

// 每个时间桶只包含聚合计数与时间范围，不携带商品原文、提示词或反馈理由.
export interface ReviewQualityTrendBucket {
  bucket_start: string;
  bucket_end: string;
  has_samples: boolean;
  sample_status: ReviewQualitySampleStatus;
  total_tasks: number;
  pending_tasks: number;
  approved_tasks: number;
  returned_tasks: number;
  closed_tasks: number;
  average_cycle_seconds: number | null;
  human_edited_tasks: number;
  human_edited_task_rate: number;
  human_versions: number;
  average_human_saves_per_task: number;
  draft_edit_events: number;
  average_changed_fields_per_edit: number | null;
  tasks_with_risk_findings: number;
  tasks_with_missing_fields: number;
  issue_classifications: number;
  confirmed_issues: number;
  false_positive_issues: number;
  /** 没有明确问题分类时为 null，页面不得显示成 0%. */
  false_positive_rate: number | null;
  missed_issue_reports: number;
  tasks_with_missed_issues: number;
  rule_feedback_dispositions: number;
  accepted_rule_feedback: number;
  rejected_rule_feedback: number;
}

/** 趋势接口的完整范围元数据与当前分页桶序列. */
export interface ReviewQualityTrendResponse {
  generated_at: string;
  scope: ReviewMetricsScope;
  bucket: ReviewQualityBucket;
  range_start: string;
  range_end: string;
  total_buckets: number;
  limit: number;
  offset: number;
  has_samples: boolean;
  sample_status: ReviewQualitySampleStatus;
  items: ReviewQualityTrendBucket[];
}

/** 审核 SLA 提醒的确定性阶段，不能由前端根据截止时间自行推断. */
export type ReviewSlaNotificationType = "upcoming" | "overdue" | "escalated";

/** 当前登录用户可见的一条审核 SLA 站内提醒. */
export interface ReviewSlaNotificationRecord {
  id: number;
  task_id: string;
  notification_type: ReviewSlaNotificationType;
  due_at: string;
  triggered_at: string;
  title: string;
  message: string;
  read_at: string | null;
}

/** 当前用户提醒的分页结果，未读数始终描述该用户全部提醒. */
export interface ReviewSlaNotificationListResponse {
  items: ReviewSlaNotificationRecord[];
  total: number;
  unread_count: number;
  limit: number;
  offset: number;
}

/** 管理员的 SLA 扫描阈值，范围由后端再次严格校验. */
export interface ReviewSlaScanRequest {
  upcoming_minutes: number;
  escalation_minutes: number;
}

/** 一次幂等 SLA 扫描的统计结果. */
export interface ReviewSlaScanResponse {
  scanned_at: string;
  scanned_tasks: number;
  created_notifications: number;
  skipped_notifications: number;
  upcoming_notifications: number;
  overdue_notifications: number;
  escalated_notifications: number;
}
