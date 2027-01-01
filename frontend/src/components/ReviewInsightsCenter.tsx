// 审核洞察工作台: 统一展示 UTC 审核质量趋势、安全 CSV 导出和当前用户的审核 SLA 站内提醒.
import { useEffect, useState, type FormEvent } from "react";

import {
  exportReviewQualityTrendsCsv,
  getErrorMessage,
  getReviewQualityTrends,
  listReviewSlaNotifications,
  markReviewSlaNotificationRead,
  scanReviewSla,
} from "../api";
import type {
  AuthSession,
  ReviewMetricsScope,
  ReviewQualityBucket,
  ReviewQualitySampleStatus,
  ReviewQualityTrendBucket,
  ReviewQualityTrendQuery,
  ReviewQualityTrendResponse,
  ReviewSlaNotificationListResponse,
  ReviewSlaNotificationRecord,
  ReviewSlaNotificationType,
  ReviewSlaScanResponse,
} from "../types";

const DAY_MS = 86_400_000;
const MAX_RANGE_DAYS = 730;
const TREND_PAGE_SIZE = 30;
const SLA_PAGE_SIZE = 10;

const SCOPE_LABELS: Record<ReviewMetricsScope, string> = {
  real_trial: "真实试用",
  internal: "内部样例与测试",
  all: "全部来源",
};

const BUCKET_LABELS: Record<ReviewQualityBucket, string> = {
  day: "UTC 日桶",
  week: "周一 00:00 UTC 周桶",
};

const SAMPLE_STATUS_LABELS: Record<ReviewQualitySampleStatus, string> = {
  has_samples: "有样本",
  no_samples: "无样本",
};

const NOTIFICATION_TYPE_LABELS: Record<ReviewSlaNotificationType, string> = {
  upcoming: "即将到期",
  overdue: "已逾期",
  escalated: "已升级",
};

interface ReviewInsightsCenterProps {
  /** 仅使用已验证的用户角色做界面权限控制, 不读取或展示会话令牌. */
  session: AuthSession;
}

interface DateRangeInput {
  from: string;
  to: string;
}

/** 内部已应用趋势查询始终带有分页字段, 避免翻页与导出时再做空值兜底. */
type AppliedReviewTrendQuery = ReviewQualityTrendQuery & {
  limit: number;
  offset: number;
};

/** 生成最近 30 个完整 UTC 日的半开区间, 结束边界停在今天 00:00. */
function defaultUtcDateRange(): DateRangeInput {
  const now = new Date();
  const todayStart = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  const endExclusive = todayStart;
  const startInclusive = endExclusive - 30 * DAY_MS;
  return {
    from: new Date(startInclusive).toISOString().slice(0, 10),
    to: new Date(endExclusive).toISOString().slice(0, 10),
  };
}

/** 把日期输入转换为明确的 UTC 零点边界; 非法日历日期返回 null. */
function utcBoundary(date: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (!match) {
    return null;
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const parsed = new Date(Date.UTC(year, month - 1, day));
  if (
    parsed.getUTCFullYear() !== year
    || parsed.getUTCMonth() !== month - 1
    || parsed.getUTCDate() !== day
  ) {
    return null;
  }
  return `${date}T00:00:00Z`;
}

/** 按稳定的 UTC 文本展示后端时间, 避免浏览器本地时区改变指标边界. */
function formatUtcDateTime(value: string | null): string {
  if (value === null || value === "") {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "—";
  }
  return `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

/** 格式化有分母的比率; 分母为零或值缺失时返回破折号, 不伪造 0%. */
function formatRate(value: number | null, denominator: number): string {
  if (value === null || denominator <= 0) {
    return "—";
  }
  return `${(value * 100).toFixed(1)}%`;
}

/** 格式化依赖任务分母的均值; 没有任务时不沿用后端占位零值. */
function formatTaskAverage(value: number, totalTasks: number): string {
  if (totalTasks <= 0) {
    return "—";
  }
  return value.toFixed(2);
}

/** 格式化可选浮点指标, 空值保持为空而不是显示零. */
function formatOptionalNumber(value: number | null, digits: number, unit = ""): string {
  if (value === null) {
    return "—";
  }
  return `${value.toFixed(digits)}${unit}`;
}

/** 校验并构造已应用的 UTC 趋势查询; 错误文案保持中文且不包含用户输入. */
function buildTrendQuery(
  scope: ReviewMetricsScope,
  bucket: ReviewQualityBucket,
  fromDate: string,
  toDate: string,
): { query: AppliedReviewTrendQuery | null; error: string | null } {
  const from = utcBoundary(fromDate);
  const to = utcBoundary(toDate);
  if (from === null || to === null) {
    return { query: null, error: "请填写有效的 UTC 开始日期和结束日期" };
  }
  const fromTime = Date.parse(from);
  const toTime = Date.parse(to);
  if (fromTime >= toTime) {
    return { query: null, error: "开始日期必须早于结束日期（结束日期不含边界）" };
  }
  if (toTime - fromTime > MAX_RANGE_DAYS * DAY_MS) {
    return { query: null, error: `查询时间范围不能超过 ${MAX_RANGE_DAYS} 天` };
  }
  return {
    query: {
      scope,
      bucket,
      from,
      to,
      limit: TREND_PAGE_SIZE,
      offset: 0,
    },
    error: null,
  };
}

/** 渲染单个趋势桶的状态徽标, 空样本桶使用明确文案而不是暗示业务为零. */
function SampleBadge({ status }: { status: ReviewQualitySampleStatus }) {
  return (
    <span className={`review-insights-sample-badge ${status}`}>
      {SAMPLE_STATUS_LABELS[status]}
    </span>
  );
}

/** 审核洞察主组件: 左侧无业务依赖, 所有权限与结果均来自认证会话和只读接口. */
export default function ReviewInsightsCenter({ session }: ReviewInsightsCenterProps) {
  const [initialRange] = useState<DateRangeInput>(defaultUtcDateRange);
  const [scope, setScope] = useState<ReviewMetricsScope>("real_trial");
  const [bucket, setBucket] = useState<ReviewQualityBucket>("day");
  const [fromDate, setFromDate] = useState(initialRange.from);
  const [toDate, setToDate] = useState(initialRange.to);
  const [appliedQuery, setAppliedQuery] = useState<AppliedReviewTrendQuery>(() => ({
    scope: "real_trial",
    bucket: "day",
    from: `${initialRange.from}T00:00:00Z`,
    to: `${initialRange.to}T00:00:00Z`,
    limit: TREND_PAGE_SIZE,
    offset: 0,
  }));
  const [trendReloadKey, setTrendReloadKey] = useState(0);
  const [trendResult, setTrendResult] = useState<ReviewQualityTrendResponse | null>(null);
  const [trendLoading, setTrendLoading] = useState(true);
  const [trendError, setTrendError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportNotice, setExportNotice] = useState<string | null>(null);

  const [unreadOnly, setUnreadOnly] = useState(false);
  const [slaPage, setSlaPage] = useState(0);
  const [slaReloadKey, setSlaReloadKey] = useState(0);
  const [slaResult, setSlaResult] = useState<ReviewSlaNotificationListResponse | null>(null);
  const [slaLoading, setSlaLoading] = useState(true);
  const [slaError, setSlaError] = useState<string | null>(null);
  const [slaNotice, setSlaNotice] = useState<string | null>(null);
  const [markingId, setMarkingId] = useState<number | null>(null);

  const [scanUpcoming, setScanUpcoming] = useState("1440");
  const [scanEscalation, setScanEscalation] = useState("1440");
  const [scanning, setScanning] = useState(false);
  const [scanError, setScanError] = useState<string | null>(null);
  const [scanResult, setScanResult] = useState<ReviewSlaScanResponse | null>(null);

  const canScan = session.user.role === "admin";
  const canMarkRead = session.user.role === "admin" || session.user.role === "reviewer";

  // 已应用查询变化时读取趋势; 取消标记避免旧请求覆盖新范围.
  useEffect(() => {
    let cancelled = false;
    setTrendLoading(true);
    setTrendError(null);
    void getReviewQualityTrends(appliedQuery)
      .then((response) => {
        if (!cancelled) {
          setTrendResult(response);
        }
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setTrendResult(null);
          setTrendError(getErrorMessage(caught));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setTrendLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [appliedQuery, trendReloadKey]);

  // 当前用户提醒列表随未读筛选、页码和刷新标记更新; 空页自动回到最后有效页.
  useEffect(() => {
    let cancelled = false;
    setSlaLoading(true);
    setSlaError(null);
    void listReviewSlaNotifications({
      unread_only: unreadOnly,
      limit: SLA_PAGE_SIZE,
      offset: slaPage * SLA_PAGE_SIZE,
    })
      .then((response) => {
        if (cancelled) {
          return;
        }
        if (response.items.length === 0 && response.total > 0 && slaPage > 0) {
          setSlaPage(Math.max(0, Math.ceil(response.total / SLA_PAGE_SIZE) - 1));
          return;
        }
        setSlaResult(response);
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setSlaError(getErrorMessage(caught));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setSlaLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [unreadOnly, slaPage, slaReloadKey]);

  /** 校验当前表单并应用新查询, 总是从第一页开始读取趋势. */
  function handleApply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = buildTrendQuery(scope, bucket, fromDate, toDate);
    setFormError(next.error);
    setExportError(null);
    setExportNotice(null);
    if (next.query !== null) {
      setAppliedQuery(next.query);
    }
  }

  /** 翻页只改变已应用查询的桶偏移量, 不改变完整范围样本状态. */
  function changeTrendPage(direction: -1 | 1) {
    if (trendResult === null) {
      return;
    }
    const nextOffset = Math.max(0, appliedQuery.offset + direction * TREND_PAGE_SIZE);
    setAppliedQuery((current) => ({ ...current, offset: nextOffset }));
  }

  /** 导出完整已应用范围; 文件名只使用 API 客户端清洗后的值并立即释放对象地址. */
  async function handleExport() {
    setExporting(true);
    setExportError(null);
    setExportNotice(null);
    try {
      const download = await exportReviewQualityTrendsCsv(appliedQuery);
      if (typeof URL.createObjectURL === "function") {
        const objectUrl = URL.createObjectURL(download.blob);
        const anchor = document.createElement("a");
        anchor.href = objectUrl;
        anchor.download = download.filename;
        anchor.style.display = "none";
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        URL.revokeObjectURL(objectUrl);
      }
      setExportNotice(`已导出 ${download.filename}`);
    } catch (caught) {
      setExportError(getErrorMessage(caught));
    } finally {
      setExporting(false);
    }
  }

  /** 切换未读筛选时回到第一页, 防止旧页码造成空白结果. */
  function toggleUnreadOnly(checked: boolean) {
    setUnreadOnly(checked);
    setSlaPage(0);
    setSlaNotice(null);
  }

  /** 标记当前用户自己的提醒已读; 失败时不改动本地列表并保留后端中文原因. */
  async function handleMarkRead(record: ReviewSlaNotificationRecord) {
    if (!canMarkRead || markingId !== null) {
      return;
    }
    setMarkingId(record.id);
    setSlaError(null);
    setSlaNotice(null);
    try {
      const updated = await markReviewSlaNotificationRead(record.id);
      const wasUnread = record.read_at === null;
      setSlaResult((current) => {
        if (current === null) {
          return current;
        }
        let items = current.items.map((item) => (item.id === updated.id ? updated : item));
        let total = current.total;
        if (unreadOnly && updated.read_at !== null) {
          items = items.filter((item) => item.id !== updated.id);
          total = Math.max(0, total - 1);
        }
        return {
          ...current,
          items,
          total,
          unread_count: wasUnread && updated.read_at !== null
            ? Math.max(0, current.unread_count - 1)
            : current.unread_count,
        };
      });
      setSlaNotice("提醒已标记为已读");
      // 未读筛选下当前页会少一项, 重新读取以补上下一页的首条提醒.
      if (unreadOnly) {
        setSlaReloadKey((value) => value + 1);
      }
    } catch (caught) {
      setSlaError(getErrorMessage(caught));
    } finally {
      setMarkingId(null);
    }
  }

  /** 管理员校验两个扫描阈值后触发幂等扫描, 并刷新自己的提醒列表. */
  async function handleScan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canScan) {
      return;
    }
    const upcomingMinutes = Number(scanUpcoming);
    const escalationMinutes = Number(scanEscalation);
    if (
      !Number.isInteger(upcomingMinutes)
      || upcomingMinutes < 1
      || upcomingMinutes > 10_080
    ) {
      setScanError("即将到期提醒窗口必须是 1 到 10080 之间的整数分钟");
      return;
    }
    if (
      !Number.isInteger(escalationMinutes)
      || escalationMinutes < 1
      || escalationMinutes > 43_200
    ) {
      setScanError("升级阈值必须是 1 到 43200 之间的整数分钟");
      return;
    }
    setScanning(true);
    setScanError(null);
    setSlaNotice(null);
    try {
      const response = await scanReviewSla({
        upcoming_minutes: upcomingMinutes,
        escalation_minutes: escalationMinutes,
      });
      setScanResult(response);
      setSlaPage(0);
      setSlaReloadKey((value) => value + 1);
      setSlaNotice(
        `SLA 扫描完成：新建 ${response.created_notifications} 条提醒，幂等跳过 ${response.skipped_notifications} 条`,
      );
    } catch (caught) {
      setScanError(getErrorMessage(caught));
    } finally {
      setScanning(false);
    }
  }

  /** 渲染趋势表的一行, 明确区分无样本桶与真实零值. */
  function renderTrendRow(item: ReviewQualityTrendBucket) {
    return (
      <tr key={item.bucket_start} className={item.sample_status === "no_samples" ? "no-samples" : ""}>
        <td className="review-insights-time-cell">{formatUtcDateTime(item.bucket_start)}</td>
        <td className="review-insights-time-cell">{formatUtcDateTime(item.bucket_end)}</td>
        <td><SampleBadge status={item.sample_status} /></td>
        <td className="numeric">{item.total_tasks}</td>
        <td className="numeric">{item.pending_tasks}</td>
        <td className="numeric">{item.approved_tasks}</td>
        <td className="numeric">{item.returned_tasks}</td>
        <td className="numeric">{item.closed_tasks}</td>
        <td className="numeric">{formatOptionalNumber(item.average_cycle_seconds, 1, " 秒")}</td>
        <td className="numeric">{item.human_edited_tasks}</td>
        <td className="numeric">{formatRate(item.human_edited_task_rate, item.total_tasks)}</td>
        <td className="numeric">{item.human_versions}</td>
        <td className="numeric">{formatTaskAverage(item.average_human_saves_per_task, item.total_tasks)}</td>
        <td className="numeric">{item.draft_edit_events}</td>
        <td className="numeric">{formatOptionalNumber(item.average_changed_fields_per_edit, 2)}</td>
        <td className="numeric">{item.tasks_with_risk_findings}</td>
        <td className="numeric">{item.tasks_with_missing_fields}</td>
        <td className="numeric">{item.issue_classifications}</td>
        <td className="numeric">{item.confirmed_issues}</td>
        <td className="numeric">{item.false_positive_issues}</td>
        <td className="numeric">{formatRate(item.false_positive_rate, item.issue_classifications)}</td>
        <td className="numeric">{item.missed_issue_reports}</td>
        <td className="numeric">{item.tasks_with_missed_issues}</td>
        <td className="numeric">{item.rule_feedback_dispositions}</td>
        <td className="numeric">{item.accepted_rule_feedback}</td>
        <td className="numeric">{item.rejected_rule_feedback}</td>
      </tr>
    );
  }

  const trendTotalPages = trendResult === null
    ? 0
    : Math.max(1, Math.ceil(trendResult.total_buckets / Math.max(1, trendResult.limit)));
  const trendPage = trendResult === null
    ? 1
    : Math.floor(trendResult.offset / Math.max(1, trendResult.limit)) + 1;
  const slaTotalPages = slaResult === null
    ? 0
    : Math.max(1, Math.ceil(slaResult.total / Math.max(1, slaResult.limit)));

  return (
    <main className="review-insights-page">
      <header className="review-insights-hero">
        <div>
          <p className="eyebrow">REVIEW INSIGHTS</p>
          <h2>审核洞察</h2>
          <p>用统一 UTC 口径查看审核质量趋势，导出完整范围 CSV，并集中处理当前账号的审核 SLA 站内提醒。</p>
        </div>
        <span className="review-insights-utc-chip">时间口径：UTC</span>
      </header>

      <section className="panel review-insights-query" aria-labelledby="review-insights-query-heading">
        <div className="panel-head">
          <div>
            <p className="eyebrow">TREND QUERY</p>
            <h3 id="review-insights-query-heading">趋势查询与导出</h3>
          </div>
          <span className="panel-count">默认仅统计真实试用</span>
        </div>
        <form className="review-insights-form" onSubmit={handleApply}>
          <label>
            <span>来源范围</span>
            <select
              aria-label="来源范围"
              value={scope}
              onChange={(event) => setScope(event.target.value as ReviewMetricsScope)}
            >
              {(Object.entries(SCOPE_LABELS) as [ReviewMetricsScope, string][]).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <fieldset className="review-insights-mode-field">
            <legend>分桶粒度</legend>
            <div className="review-insights-mode-switch" role="group" aria-label="分桶粒度">
              {(["day", "week"] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  className={bucket === value ? "active" : ""}
                  aria-pressed={bucket === value}
                  onClick={() => setBucket(value)}
                >
                  {value === "day" ? "日桶" : "周桶"}
                </button>
              ))}
            </div>
          </fieldset>
          <label>
            <span>开始日期（UTC，含）</span>
            <input
              type="date"
              aria-label="开始日期（UTC，含）"
              value={fromDate}
              onChange={(event) => setFromDate(event.target.value)}
            />
          </label>
          <label>
            <span>结束日期（UTC，不含）</span>
            <input
              type="date"
              aria-label="结束日期（UTC，不含）"
              value={toDate}
              onChange={(event) => setToDate(event.target.value)}
            />
          </label>
          <div className="review-insights-form-actions">
            <button
              className="primary-button"
              type="submit"
              disabled={trendLoading || exporting}
            >
              {trendLoading ? "读取中…" : "应用查询"}
            </button>
            <button
              className="secondary-button"
              type="button"
              disabled={trendLoading || exporting}
              onClick={() => setTrendReloadKey((value) => value + 1)}
            >
              重新加载
            </button>
            <button
              className="secondary-button"
              type="button"
              disabled={exporting}
              onClick={() => void handleExport()}
            >
              {exporting ? "导出中…" : "导出 CSV"}
            </button>
          </div>
        </form>
        <p className="review-insights-query-note">
          开始日期含边界、结束日期不含边界；无时区日期按 UTC 零点解释。周桶固定从周一 00:00 UTC 开始。
          导出使用当前已应用查询的完整范围，不受趋势分页影响。
        </p>
        {formError ? <div className="action-error" role="alert">{formError}</div> : null}
        {exportError ? <div className="action-error" role="alert">{exportError}</div> : null}
        {exportNotice ? <div className="review-insights-notice" role="status">{exportNotice}</div> : null}
      </section>

      <section className="review-insights-meta" aria-label="趋势查询范围与样本状态">
        <div>
          <span>来源</span>
          <strong>{SCOPE_LABELS[trendResult?.scope ?? appliedQuery.scope]}</strong>
        </div>
        <div>
          <span>分桶</span>
          <strong>{BUCKET_LABELS[trendResult?.bucket ?? appliedQuery.bucket]}</strong>
        </div>
        <div className="review-insights-meta-wide">
          <span>UTC 范围</span>
          <strong>
            {formatUtcDateTime(trendResult?.range_start ?? appliedQuery.from)}
            {" 至 "}
            {formatUtcDateTime(trendResult?.range_end ?? appliedQuery.to)}
          </strong>
        </div>
        <div>
          <span>桶总数</span>
          <strong>{trendResult?.total_buckets ?? "—"}</strong>
        </div>
        <div>
          <span>完整范围样本状态</span>
          <strong className={trendResult?.sample_status === "no_samples" ? "no-samples-text" : ""}>
            {trendResult ? SAMPLE_STATUS_LABELS[trendResult.sample_status] : "读取中"}
          </strong>
        </div>
      </section>

      <section className="panel review-insights-trend-panel" aria-label="审核质量趋势">
        <div className="panel-head">
          <div>
            <p className="eyebrow">QUALITY TREND</p>
            <h3>审核质量趋势</h3>
          </div>
          <span className="panel-count">
            {trendResult
              ? `第 ${appliedQuery.offset + 1}–${Math.min(appliedQuery.offset + trendResult.items.length, trendResult.total_buckets)} 个桶 · 共 ${trendResult.total_buckets} 个`
              : "等待数据"}
          </span>
        </div>

        {trendError ? <div className="action-error" role="alert">{trendError}</div> : null}
        {trendLoading && trendResult === null ? (
          <div className="center-state" role="status">
            <span className="spinner large" aria-hidden="true" />
            <strong>正在读取审核质量趋势…</strong>
          </div>
        ) : null}
        {trendResult !== null && trendResult.sample_status === "no_samples" ? (
          <div className="review-insights-empty-semantics" role="status">
            <strong>当前查询范围没有可用样本</strong>
            <span>平均周期、平均改动字段数和误报率保持为空，不将无数据解释为 0% 误报率或趋势改善。</span>
          </div>
        ) : null}
        {trendResult !== null && trendResult.items.length === 0 ? (
          <div className="review-insights-empty-semantics" role="status">
            <strong>当前分页没有趋势桶</strong>
            <span>请调整时间范围或返回上一页查看已有聚合。</span>
          </div>
        ) : null}
        {trendResult !== null && trendResult.items.length > 0 ? (
          <div className="review-insights-table-scroll">
            <table className="review-insights-trend-table">
              <thead>
                <tr className="review-insights-group-row">
                  <th colSpan={3}>时间与样本</th>
                  <th colSpan={5}>任务状态</th>
                  <th colSpan={1}>平均周期</th>
                  <th colSpan={6}>人工编辑</th>
                  <th colSpan={2}>风险与缺失</th>
                  <th colSpan={4}>问题反馈</th>
                  <th colSpan={2}>漏报线索</th>
                  <th colSpan={3}>规则反馈处置</th>
                </tr>
                <tr>
                  <th>桶开始（UTC）</th>
                  <th>桶结束（UTC）</th>
                  <th>样本状态</th>
                  <th>任务总数</th>
                  <th>待审核</th>
                  <th>已通过</th>
                  <th>已退回</th>
                  <th>已关闭</th>
                  <th>平均周期</th>
                  <th>人工编辑任务</th>
                  <th>人工编辑任务率</th>
                  <th>人工版本数</th>
                  <th>平均人工保存/任务</th>
                  <th>人工保存事件</th>
                  <th>平均每次编辑改动字段</th>
                  <th>带风险任务</th>
                  <th>缺失字段任务</th>
                  <th>问题分类数</th>
                  <th>有效问题</th>
                  <th>误报问题</th>
                  <th>误报率</th>
                  <th>漏报线索</th>
                  <th>涉及漏报任务</th>
                  <th>规则反馈总处置</th>
                  <th>接受规则反馈</th>
                  <th>拒绝规则反馈</th>
                </tr>
              </thead>
              <tbody>{trendResult.items.map(renderTrendRow)}</tbody>
            </table>
          </div>
        ) : null}
        {trendResult !== null && trendResult.total_buckets > trendResult.limit ? (
          <div className="review-insights-pagination">
            <button
              className="secondary-button"
              type="button"
              disabled={appliedQuery.offset === 0 || trendLoading}
              onClick={() => changeTrendPage(-1)}
            >
              上一页
            </button>
            <span>第 {trendPage} / {trendTotalPages} 页 · 每页 {trendResult.limit} 个桶</span>
            <button
              className="secondary-button"
              type="button"
              disabled={appliedQuery.offset + trendResult.limit >= trendResult.total_buckets || trendLoading}
              onClick={() => changeTrendPage(1)}
            >
              下一页
            </button>
          </div>
        ) : null}
      </section>

      <div className={canScan ? "review-insights-sla-layout" : "review-insights-sla-layout single"}>
        {canScan ? (
          <section className="panel review-insights-scan-panel" aria-labelledby="review-sla-scan-heading">
            <div className="panel-head">
              <div>
                <p className="eyebrow">ADMIN SCAN</p>
                <h3 id="review-sla-scan-heading">审核 SLA 扫描</h3>
              </div>
              <span className="panel-count">仅管理员</span>
            </div>
            <p className="review-insights-query-note">
              扫描只生成站内提醒，不改变任务状态、负责人或草稿版本；重复扫描保持幂等。
            </p>
            <form className="review-insights-scan-form" onSubmit={handleScan}>
              <label>
                <span>即将到期提醒窗口（分钟）</span>
                <input
                  type="number"
                  min={1}
                  max={10080}
                  step={1}
                  aria-label="即将到期提醒窗口（分钟）"
                  value={scanUpcoming}
                  onChange={(event) => setScanUpcoming(event.target.value)}
                />
              </label>
              <label>
                <span>升级阈值（分钟）</span>
                <input
                  type="number"
                  min={1}
                  max={43200}
                  step={1}
                  aria-label="升级阈值（分钟）"
                  value={scanEscalation}
                  onChange={(event) => setScanEscalation(event.target.value)}
                />
              </label>
              <button className="primary-button" type="submit" disabled={scanning}>
                {scanning ? "扫描中…" : "扫描审核 SLA"}
              </button>
            </form>
            {scanError ? <div className="action-error" role="alert">{scanError}</div> : null}
            {scanResult ? (
              <div className="review-insights-scan-result" role="status">
                <strong>最近扫描：{formatUtcDateTime(scanResult.scanned_at)}</strong>
                <dl>
                  <div><dt>扫描任务</dt><dd>{scanResult.scanned_tasks}</dd></div>
                  <div><dt>新建提醒</dt><dd>{scanResult.created_notifications}</dd></div>
                  <div><dt>幂等跳过</dt><dd>{scanResult.skipped_notifications}</dd></div>
                  <div><dt>即将到期</dt><dd>{scanResult.upcoming_notifications}</dd></div>
                  <div><dt>已逾期</dt><dd>{scanResult.overdue_notifications}</dd></div>
                  <div><dt>已升级</dt><dd>{scanResult.escalated_notifications}</dd></div>
                </dl>
              </div>
            ) : null}
          </section>
        ) : null}

        <section className="panel review-insights-sla-panel" aria-labelledby="review-sla-list-heading">
          <div className="panel-head">
            <div>
              <p className="eyebrow">MY SLA INBOX</p>
              <h3 id="review-sla-list-heading">我的审核 SLA 提醒</h3>
            </div>
            <span className="panel-count">
              未读 {slaResult?.unread_count ?? 0} 条 · 当前筛选 {slaResult?.total ?? 0} 条
            </span>
          </div>
          <div className="review-insights-sla-toolbar">
            <label className="review-insights-checkbox">
              <input
                type="checkbox"
                checked={unreadOnly}
                onChange={(event) => toggleUnreadOnly(event.target.checked)}
                disabled={slaLoading}
              />
              <span>仅看未读</span>
            </label>
            <button
              className="secondary-button"
              type="button"
              disabled={slaLoading}
              onClick={() => setSlaReloadKey((value) => value + 1)}
            >
              {slaLoading ? "刷新中…" : "刷新提醒"}
            </button>
          </div>
          {!canMarkRead ? (
            <p className="review-insights-readonly-note">当前角色可查看提醒；只有管理员和审核员可标记已读。</p>
          ) : null}
          {slaError ? <div className="action-error" role="alert">{slaError}</div> : null}
          {slaNotice ? <div className="review-insights-notice" role="status">{slaNotice}</div> : null}
          {slaLoading && slaResult === null ? (
            <div className="center-state" role="status">
              <span className="spinner large" aria-hidden="true" />
              <strong>正在读取审核 SLA 提醒…</strong>
            </div>
          ) : null}
          {slaResult !== null && slaResult.items.length === 0 ? (
            <div className="review-insights-empty-semantics" role="status">
              <strong>{unreadOnly ? "当前没有未读审核 SLA 提醒" : "当前没有审核 SLA 提醒"}</strong>
              <span>提醒只显示当前登录用户作为接收人的记录，不展示其他账号的提醒。</span>
            </div>
          ) : null}
          {slaResult !== null && slaResult.items.length > 0 ? (
            <ul className="review-insights-sla-list">
              {slaResult.items.map((record) => {
                const unread = record.read_at === null;
                return (
                  <li key={record.id} className={unread ? "unread" : ""}>
                    <div className="review-insights-sla-item-head">
                      <span className={`review-insights-sla-type type-${record.notification_type}`}>
                        {NOTIFICATION_TYPE_LABELS[record.notification_type]}
                      </span>
                      <span className={unread ? "unread-state" : "read-state"}>{unread ? "未读" : "已读"}</span>
                    </div>
                    <strong>{record.title}</strong>
                    <p>{record.message}</p>
                    <dl className="review-insights-sla-meta">
                      <div><dt>任务编号</dt><dd className="review-insights-task-id">{record.task_id}</dd></div>
                      <div><dt>截止时间</dt><dd>{formatUtcDateTime(record.due_at)}</dd></div>
                      <div><dt>触发时间</dt><dd>{formatUtcDateTime(record.triggered_at)}</dd></div>
                      {record.read_at ? <div><dt>已读时间</dt><dd>{formatUtcDateTime(record.read_at)}</dd></div> : null}
                    </dl>
                    {canMarkRead && unread ? (
                      <button
                        className="secondary-button"
                        type="button"
                        disabled={markingId !== null}
                        onClick={() => void handleMarkRead(record)}
                      >
                        {markingId === record.id ? "标记中…" : "标记已读"}
                      </button>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          ) : null}
          {slaResult !== null && slaResult.total > SLA_PAGE_SIZE ? (
            <div className="review-insights-pagination">
              <button
                className="secondary-button"
                type="button"
                disabled={slaPage === 0 || slaLoading}
                onClick={() => setSlaPage((current) => Math.max(0, current - 1))}
              >
                上一页
              </button>
              <span>第 {slaPage + 1} / {slaTotalPages} 页 · 每页 {SLA_PAGE_SIZE} 条</span>
              <button
                className="secondary-button"
                type="button"
                disabled={slaPage + 1 >= slaTotalPages || slaLoading}
                onClick={() => setSlaPage((current) => current + 1)}
              >
                下一页
              </button>
            </div>
          ) : null}
        </section>
      </div>
    </main>
  );
}
