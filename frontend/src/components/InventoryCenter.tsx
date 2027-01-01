// 库存中心: 读取服务端只读健康视图, 展示规则状态、全量摘要和补货待办分页.
import { useEffect, useState } from "react";

import { getErrorMessage, getInventoryHealth } from "../api";
import { executionStatusLabel, formatDateTime, isPausedByInventory } from "../format";
import type {
  InventoryHealthIssue,
  InventoryHealthResponse,
  InventoryHealthSummary,
} from "../types";

interface InventoryCenterProps {
  /** 前往执行中心继续单 SKU 或批量库存演练. */
  onOpenExecutions: () => void;
}

type InventoryFilter = "all" | InventoryHealthIssue;

const PAGE_SIZE = 20;
const FILTER_OPTIONS: Array<[InventoryFilter, string]> = [
  ["all", "全部"],
  ["zero_stock", "零库存"],
  ["low_stock", "低库存"],
  ["unreported_inventory", "未上报"],
  ["inventory_rule_paused", "规则暂停"],
  ["manual_paused", "人工暂停"],
];
const ISSUE_LABELS: Record<InventoryHealthIssue, string> = {
  zero_stock: "零库存",
  low_stock: "低库存",
  unreported_inventory: "未上报库存",
  inventory_rule_paused: "库存规则暂停",
  manual_paused: "人工暂停",
};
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

/** 展示 sandbox 库存健康摘要和补货待办, 规则状态和统计均以服务端为准. */
export default function InventoryCenter({ onOpenExecutions }: InventoryCenterProps) {
  const [data, setData] = useState<InventoryHealthResponse | null>(null);
  const [filter, setFilter] = useState<InventoryFilter>("all");
  const [offset, setOffset] = useState(0);
  const [reloadVersion, setReloadVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const response = await getInventoryHealth({
          ...(filter === "all" ? {} : { issue_filter: filter }),
          limit: PAGE_SIZE,
          offset,
        });
        if (!cancelled) {
          setData(response);
        }
      } catch (caught) {
        if (!cancelled) {
          setError(getErrorMessage(caught));
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [filter, offset, reloadVersion]);

  const summary = data?.summary ?? EMPTY_SUMMARY;
  const hasRows = data !== null && data.items.length > 0;
  const emptyDatabase = data?.summary.total_executions === 0;
  const pageStart = data && data.total > 0 ? data.offset + 1 : 0;
  const pageEnd = data ? Math.min(data.offset + data.items.length, data.total) : 0;

  /** 切换问题筛选时回到第一页, 避免沿用旧偏移得到空页. */
  function selectFilter(nextFilter: InventoryFilter) {
    setFilter(nextFilter);
    setOffset(0);
  }

  return (
    <main className="inventory-page">
      <header className="overview-hero">
        <div>
          <p className="eyebrow">INVENTORY HEALTH · SANDBOX</p>
          <h2>库存中心</h2>
          <p>查看模拟库存健康、规则暂停来源和待补货任务。当前库存来自页面演练或库存同步记录，不是真实仓库数据。</p>
        </div>
        <div className="overview-hero-actions">
          <span className="sandbox-banner">SANDBOX · 模拟库存</span>
          <button
            className="secondary-button"
            type="button"
            onClick={() => setReloadVersion((current) => current + 1)}
            disabled={loading}
          >
            {loading ? "刷新中…" : "刷新库存"}
          </button>
        </div>
      </header>
      {error ? <div className="action-error" role="alert">{error}</div> : null}

      {data ? (
        <section
          className={`inventory-rule-state ${data.rule_enabled ? "enabled" : "disabled"}`}
          aria-label="库存规则状态"
        >
          <div>
            <span>自动上下架规则</span>
            <strong>{data.rule_enabled ? "已启用" : "已停用"}</strong>
          </div>
          <p>当前低库存阈值 <strong>{data.threshold}</strong></p>
        </section>
      ) : null}

      <section className="overview-metrics inventory-metrics" aria-label="库存关键数量">
        <article className="overview-metric tone-blue">
          <span>执行任务</span>
          <strong>{summary.total_executions}</strong>
          <small>已上报 {summary.reported_inventory} · 未上报 {summary.unreported_inventory}</small>
        </article>
        <article className="overview-metric tone-green">
          <span>可售库存合计</span>
          <strong>{summary.active_stock_total}</strong>
          <small>仅统计可售且已上报的记录</small>
        </article>
        <article className="overview-metric tone-amber">
          <span>零库存记录</span>
          <strong>{summary.zero_stock}</strong>
          <small>库存数量等于 0</small>
        </article>
        <article className="overview-metric tone-amber">
          <span>达到或低于阈值</span>
          <strong>{summary.at_or_below_threshold}</strong>
          <small>当前阈值 {data?.threshold ?? 0}</small>
        </article>
        <article className="overview-metric tone-red">
          <span>库存规则暂停</span>
          <strong>{summary.inventory_rule_paused}</strong>
          <small>补货后可自动恢复</small>
        </article>
        <article className="overview-metric tone-red">
          <span>人工暂停</span>
          <strong>{summary.manual_paused}</strong>
          <small>库存规则不会自动恢复</small>
        </article>
      </section>

      <section className="inventory-rules-guide">
        <div><strong>规则 1</strong><span>可售商品库存为 0 → 自动暂停并读回确认</span></div>
        <div><strong>规则 2</strong><span>库存规则暂停的商品补货 → 自动恢复可售</span></div>
        <div><strong>规则 3</strong><span>人工暂停的商品补货 → 保持暂停，等待人工恢复</span></div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <div><p className="eyebrow">INVENTORY WATCHLIST</p><h3>补货待办</h3></div>
          <div className="inventory-filters" role="tablist" aria-label="库存问题筛选">
            {FILTER_OPTIONS.map(([value, label]) => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={filter === value}
                className={filter === value ? "active" : ""}
                onClick={() => selectFilter(value)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        {loading ? (
          <div className="queue-placeholder" role="status">
            <strong>正在读取库存健康视图…</strong>
            <span>服务端正在汇总当前 sandbox 执行任务</span>
          </div>
        ) : null}
        {!loading && !error && emptyDatabase ? (
          <div className="queue-placeholder">
            <strong>还没有库存演练数据</strong>
            <span>先到平台执行中心提交商品，再上报或导入模拟库存。</span>
          </div>
        ) : null}
        {!loading && !error && hasRows ? (
          <div className="inventory-table-wrap">
            <table className="inventory-table">
              <thead>
                <tr>
                  <th>SKU / 商品</th>
                  <th>平台状态</th>
                  <th>模拟库存</th>
                  <th>问题标签</th>
                  <th>暂停来源</th>
                  <th>外部编号</th>
                  <th>更新时间</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((item) => {
                  const inventoryPaused = isPausedByInventory(item);
                  return (
                    <tr key={item.id}>
                      <td>
                        <strong>{item.sku}</strong>
                        <small>{item.listing_task_id.slice(0, 8)} · 草稿 v{item.listing_version}</small>
                      </td>
                      <td><span className={`execution-status status-${item.status}`}>{executionStatusLabel(item.status)}</span></td>
                      <td>
                        <strong className={item.inventory_quantity === 0 ? "stock-zero" : ""}>
                          {item.inventory_quantity ?? "未上报"}
                        </strong>
                      </td>
                      <td>
                        <div className="inventory-issue-tags">
                          {item.issues.length > 0 ? item.issues.map((issue) => (
                            <span key={issue} className={`inventory-issue issue-${issue}`}>
                              {ISSUE_LABELS[issue]}
                            </span>
                          )) : <span className="inventory-issue issue-healthy">无异常</span>}
                        </div>
                      </td>
                      <td>
                        {inventoryPaused ? (
                          <span className="count-chip warn">库存规则暂停</span>
                        ) : item.status === "paused" ? (
                          <span className="count-chip danger">人工/其他暂停</span>
                        ) : (
                          <span className="count-chip ok">非暂停</span>
                        )}
                      </td>
                      <td><code>{item.external_id ?? "-"}</code></td>
                      <td>{formatDateTime(item.updated_at)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : null}
        {!loading && !error && data && !emptyDatabase && !hasRows ? (
          <div className="check-ok">当前筛选条件下没有待办记录</div>
        ) : null}
        {data && data.total > 0 ? (
          <div className="inventory-pagination" aria-label="补货待办分页">
            <button
              className="secondary-button"
              type="button"
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              disabled={loading || offset === 0}
            >
              上一页
            </button>
            <span>第 {pageStart}-{pageEnd} 条，共 {data.total} 条</span>
            <button
              className="secondary-button"
              type="button"
              onClick={() => setOffset(offset + PAGE_SIZE)}
              disabled={loading || offset + PAGE_SIZE >= data.total}
            >
              下一页
            </button>
          </div>
        ) : null}
        <div className="inventory-footer">
          <p>批量库存清单和单 SKU 库存规则操作在平台执行中心完成；本页面只读展示当前 sandbox 状态。</p>
          <button className="primary-button" type="button" onClick={onOpenExecutions}>
            去执行中心演练库存规则
          </button>
        </div>
      </section>
    </main>
  );
}
