// 独立审计中心: 统一检索审核、平台执行和库存不可变事件, 并按同一筛选条件导出.
import { useEffect, useState, type FormEvent } from "react";

import { exportAuditEventsCsv, getErrorMessage, listAuditEvents } from "../api";
import { formatDateTime } from "../format";
import type { AuditDomain, AuditEvent, AuditEventListResponse, AuditEventQuery } from "../types";

interface AuditCenterProps {
  /** 从审计记录前往对应业务页面继续核对, 不在审计页修改原始事件. */
  onOpenDomain: (domain: AuditDomain) => void;
}

interface AuditFilters {
  /** 空字符串表示全部领域. */
  domain: AuditDomain | "";
  eventType: string;
  actor: string;
  keyword: string;
  occurredFrom: string;
  occurredTo: string;
}

const PAGE_SIZE = 25;

const EMPTY_FILTERS: AuditFilters = {
  domain: "",
  eventType: "",
  actor: "",
  keyword: "",
  occurredFrom: "",
  occurredTo: "",
};

const DOMAIN_LABELS: Record<AuditDomain, string> = {
  review: "审核",
  execution: "平台执行",
  inventory: "库存",
  rules: "规则配置",
  auth: "认证与账号",
};

const EVENT_OPTIONS: Record<AuditDomain, Array<[string, string]>> = {
  review: [
    ["created", "创建审核任务"],
    ["draft_edited", "保存人工修改草稿"],
    ["approved", "审核通过"],
    ["returned", "退回修改"],
    ["reopened", "重新打开修订"],
  ],
  execution: [
    ["submission_requested", "提交已请求"],
    ["submission_confirmed", "提交已确认"],
    ["submission_failed", "提交失败"],
    ["submission_unknown", "提交结果未知"],
    ["pause_requested", "请求暂停"],
    ["pause_confirmed", "暂停已确认"],
    ["pause_failed", "暂停失败"],
    ["pause_unknown", "暂停结果未知"],
    ["resume_requested", "请求恢复"],
    ["resume_confirmed", "恢复已确认"],
    ["resume_failed", "恢复失败"],
    ["resume_unknown", "恢复结果未知"],
    ["reconciliation_started", "开始对账"],
    ["reconciliation_deferred", "对账暂未完成"],
    ["reconciliation_completed", "对账完成"],
  ],
  inventory: [["inventory_reported", "上报库存"]],
  rules: [
    ["rule_initialized", "初始化规则配置"],
    ["rule_updated", "更新规则配置"],
  ],
  auth: [
    ["login_succeeded", "登录成功"],
    ["login_failed", "登录失败"],
    ["logout", "退出登录"],
    ["user_created", "创建本地账号"],
    ["user_updated", "更新本地账号"],
    ["session_revoked", "撤销登录会话"],
    ["other_sessions_revoked", "撤销其他登录会话"],
  ],
};

const DOMAIN_PAGE_LABELS: Record<AuditDomain, string> = {
  review: "去审核工作台",
  execution: "去执行中心",
  inventory: "去库存中心",
  rules: "去规则配置",
  auth: "去账号管理",
};

/** 把浏览器本地日期时间输入转成 UTC ISO, 空值或无效值表示不筛选. */
function toUtcIso(localValue: string): string | undefined {
  if (!localValue) {
    return undefined;
  }
  const value = new Date(localValue);
  return Number.isNaN(value.getTime()) ? undefined : value.toISOString();
}

/** 把页面筛选项转换为后端查询; 文本去除首尾空白, 空条件不发送. */
function buildAuditQuery(filters: AuditFilters, offset: number, limit?: number): AuditEventQuery {
  const query: AuditEventQuery = {};
  if (filters.domain) { query.domain = filters.domain; }
  if (filters.eventType) { query.event_type = filters.eventType; }
  const actor = filters.actor.trim();
  const keyword = filters.keyword.trim();
  if (actor) { query.actor = actor; }
  if (keyword) { query.q = keyword; }
  const occurredFrom = toUtcIso(filters.occurredFrom);
  const occurredTo = toUtcIso(filters.occurredTo);
  if (occurredFrom) { query.occurred_from = occurredFrom; }
  if (occurredTo) { query.occurred_to = occurredTo; }
  if (limit !== undefined) {
    query.limit = limit;
    query.offset = offset;
  }
  return query;
}

/** 显示当前领域可选的稳定事件类型, 切换领域时由上层清空旧事件筛选. */
function eventOptionsFor(domain: AuditDomain | ""): Array<[string, string]> {
  if (domain) {
    return EVENT_OPTIONS[domain];
  }
  return Object.values(EVENT_OPTIONS).flat();
}

/** 触发浏览器保存后端返回的 CSV 文件. */
function saveDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

/** 跨审核、执行和库存记录提供只读搜索、分页和 CSV 导出. */
export default function AuditCenter({ onOpenDomain }: AuditCenterProps) {
  const [filters, setFilters] = useState<AuditFilters>(EMPTY_FILTERS);
  const [appliedFilters, setAppliedFilters] = useState<AuditFilters>(EMPTY_FILTERS);
  const [offset, setOffset] = useState(0);
  const [reloadKey, setReloadKey] = useState(0);
  const [result, setResult] = useState<AuditEventListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    void listAuditEvents(buildAuditQuery(appliedFilters, offset, PAGE_SIZE))
      .then((response) => {
        if (!cancelled) {
          setResult(response);
        }
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setError(getErrorMessage(caught));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => { cancelled = true; };
  }, [appliedFilters, offset, reloadKey]);

  /** 点击“应用筛选”后从第一页重新查询, 保留输入内容方便继续调整. */
  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setNotice(null);
    setOffset(0);
    setAppliedFilters({ ...filters });
  }

  /** 清空输入和已应用条件, 回到最新事件的默认列表. */
  function resetFilters() {
    setNotice(null);
    setFilters({ ...EMPTY_FILTERS });
    setOffset(0);
    setAppliedFilters({ ...EMPTY_FILTERS });
  }

  /** 更新单个筛选项; 领域变化时清除不再适用的事件类型. */
  function changeFilter<Key extends keyof AuditFilters>(key: Key, value: AuditFilters[Key]) {
    setFilters((current) => ({
      ...current,
      [key]: value,
      ...(key === "domain" ? { eventType: "" } : {}),
    }));
  }

  /** 按当前已应用筛选导出全部记录, 导出不依赖当前分页. */
  async function handleExport() {
    setExporting(true);
    setError(null);
    setNotice(null);
    try {
      const download = await exportAuditEventsCsv(buildAuditQuery(appliedFilters, 0));
      saveDownload(download.blob, download.filename);
      setNotice("CSV 已生成，导出范围与当前已应用筛选一致。");
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setExporting(false);
    }
  }

  const endOffset = result === null ? 0 : Math.min(result.offset + result.items.length, result.total);

  return (
    <main className="audit-page">
      <header className="overview-hero audit-hero">
        <div>
          <p className="eyebrow">UNIFIED AUDIT TRAIL · READ ONLY</p>
          <h2>独立审计中心</h2>
          <p>跨审核任务、平台执行与库存上报检索不可变事件。页面只读，所有筛选和导出由后端统一执行。</p>
        </div>
        <div className="overview-hero-actions audit-hero-actions">
          <span className="sandbox-banner">只读审计 · 本地 SQLite</span>
          <button className="secondary-button" type="button" onClick={() => setReloadKey((value) => value + 1)} disabled={loading}>{loading ? "刷新中…" : "刷新审计"}</button>
          <button className="primary-button" type="button" onClick={() => void handleExport()} disabled={exporting}>{exporting ? "正在导出…" : "导出 CSV"}</button>
        </div>
      </header>

      {error ? <div className="action-error" role="alert">{error}</div> : null}
      {notice ? <div className="audit-notice" role="status">{notice}</div> : null}

      <section className="audit-guidance" aria-label="审计边界说明">
        <div><strong>统一来源</strong><span>审核、平台执行、库存观察与规则版本直接读取原始表</span></div>
        <div><strong>不重复计数</strong><span>库存上报归入库存域，执行域的镜像事件不重复展示</span></div>
        <div><strong>可核对导出</strong><span>单次最多 10,000 条，超量要求缩小范围；时间显示为本地时区</span></div>
      </section>

      <form className="panel audit-filter-panel" onSubmit={applyFilters} aria-label="审计筛选">
        <div className="panel-head">
          <div><p className="eyebrow">FILTERS</p><h3>筛选审计记录</h3></div>
          <span className="panel-count">输入修改后点击应用，导出使用已应用条件</span>
        </div>
        <div className="audit-filter-grid">
          <label><span>业务领域</span><select value={filters.domain} onChange={(event) => changeFilter("domain", event.target.value as AuditDomain | "")}><option value="">全部领域</option><option value="review">审核</option><option value="execution">平台执行</option><option value="inventory">库存</option><option value="rules">规则配置</option><option value="auth">认证与账号</option></select></label>
          <label><span>事件类型</span><select value={filters.eventType} onChange={(event) => changeFilter("eventType", event.target.value)}><option value="">全部事件</option>{eventOptionsFor(filters.domain).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label><span>操作人包含</span><input value={filters.actor} onChange={(event) => changeFilter("actor", event.target.value)} placeholder="例如：运营小王" maxLength={100} /></label>
          <label className="audit-keyword-field"><span>全文关键词</span><input value={filters.keyword} onChange={(event) => changeFilter("keyword", event.target.value)} placeholder="SKU、资源编号、摘要或详情" maxLength={200} /></label>
          <label><span>开始时间（本地）</span><input type="datetime-local" value={filters.occurredFrom} onChange={(event) => changeFilter("occurredFrom", event.target.value)} /></label>
          <label><span>结束时间（本地）</span><input type="datetime-local" value={filters.occurredTo} onChange={(event) => changeFilter("occurredTo", event.target.value)} /></label>
        </div>
        <div className="audit-filter-actions">
          <button className="secondary-button" type="button" onClick={resetFilters} disabled={loading}>重置筛选</button>
          <button className="primary-button" type="submit" disabled={loading}>{loading ? "查询中…" : "应用筛选"}</button>
        </div>
      </form>

      <section className="panel audit-results-panel" aria-labelledby="audit-results-heading">
        <div className="panel-head">
          <div><p className="eyebrow">AUDIT TRAIL</p><h3 id="audit-results-heading">审计事件</h3></div>
          <span className="panel-count">{result ? `共 ${result.total} 条 · 当前 ${result.offset + 1}–${endOffset}` : "等待查询"}</span>
        </div>
        {loading && result === null ? <div className="queue-placeholder" role="status"><strong>正在读取审计事件…</strong><span>统一汇总审核、执行和库存记录</span></div> : null}
        {!loading && !error && result?.items.length === 0 ? <div className="queue-placeholder"><strong>没有符合条件的审计事件</strong><span>调整领域、时间范围或关键词后再查询。</span></div> : null}
        {result && result.items.length > 0 ? (
          <div className="audit-table-wrap">
            <table className="audit-table">
              <thead><tr><th>发生时间</th><th>领域 / 事件</th><th>操作人</th><th>业务资源</th><th>摘要与详情</th><th>来源</th></tr></thead>
              <tbody>
                {result.items.map((item) => <AuditRow key={item.id} event={item} onOpenDomain={onOpenDomain} />)}
              </tbody>
            </table>
          </div>
        ) : null}
        {result && result.total > 0 ? (
          <div className="audit-pagination">
            <button className="secondary-button" type="button" onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))} disabled={loading || offset === 0}>上一页</button>
            <span>第 {Math.floor(offset / PAGE_SIZE) + 1} 页 · 每页 {PAGE_SIZE} 条</span>
            <button className="secondary-button" type="button" onClick={() => setOffset(offset + PAGE_SIZE)} disabled={loading || offset + PAGE_SIZE >= result.total}>下一页</button>
          </div>
        ) : null}
      </section>
    </main>
  );
}

interface AuditRowProps {
  /** 后端返回的一条统一事件. */
  event: AuditEvent;
  /** 跳转到对应业务页面继续核对. */
  onOpenDomain: (domain: AuditDomain) => void;
}

/** 渲染单条审计事件及可核对的资源定位信息. */
function AuditRow({ event, onOpenDomain }: AuditRowProps) {
  return (
    <tr>
      <td><time dateTime={event.occurred_at}>{formatDateTime(event.occurred_at)}</time><small>{event.domain}:{event.event_type}</small></td>
      <td><span className={`audit-domain audit-domain-${event.domain}`}>{DOMAIN_LABELS[event.domain]}</span><strong>{event.summary}</strong></td>
      <td>{event.actor}</td>
      <td><strong>{event.resource_name}</strong><small>{event.sku ?? "未记录 SKU"}</small><code title={event.resource_id}>{event.resource_id.slice(0, 12)}</code></td>
      <td><span>{event.detail ?? "无补充详情"}</span>{event.quantity !== null ? <small>数量 {event.quantity}</small> : null}{event.version !== null ? <small>版本 v{event.version}</small> : null}</td>
      <td><button className="audit-resource-link" type="button" onClick={() => onOpenDomain(event.domain)}>{DOMAIN_PAGE_LABELS[event.domain]}</button></td>
    </tr>
  );
}
