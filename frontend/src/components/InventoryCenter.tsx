// 库存中心: 用 sandbox 执行记录展示模拟库存、暂停来源和自动规则, 不伪造真实仓库数据.
import { useEffect, useState } from "react";

import { getErrorMessage, listExecutions } from "../api";
import { executionStatusLabel, formatDateTime, isPausedByInventory } from "../format";
import type { ExecutionDetail, ExecutionStatus } from "../types";

interface InventoryCenterProps {
  /** 前往执行中心继续单 SKU 或批量库存演练. */
  onOpenExecutions: () => void;
}

type InventoryFilter = "all" | "active" | "paused" | "unreported";

const EXECUTION_PAGE_SIZE = 100;

/** 分页读取全部执行记录, 防止库存指标只统计前 100 条而静默漏算. */
async function listAllInventoryExecutions(): Promise<ExecutionDetail[]> {
  const items: ExecutionDetail[] = [];
  let offset = 0;
  let total = 0;
  let pageSize = EXECUTION_PAGE_SIZE;

  do {
    const page = await listExecutions(EXECUTION_PAGE_SIZE, offset);
    items.push(...page.items);
    total = page.total;
    pageSize = page.items.length;
    offset += pageSize;
  } while (pageSize > 0 && offset < total);

  return items;
}

/** 展示 sandbox 库存清单、规则说明和暂停来源. */
export default function InventoryCenter({ onOpenExecutions }: InventoryCenterProps) {
  const [executions, setExecutions] = useState<ExecutionDetail[]>([]);
  const [filter, setFilter] = useState<InventoryFilter>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  /** 加载全部执行记录, 以其中最近一次库存上报作为当前模拟库存. */
  async function load() {
    setLoading(true);
    setError(null);
    try {
      setExecutions(await listAllInventoryExecutions());
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  const reported = executions.filter((item) => item.inventory_quantity !== null);
  const zeroStock = reported.filter((item) => item.inventory_quantity === 0);
  const autoPaused = executions.filter(isPausedByInventory);
  const activeStock = executions
    .filter((item) => item.status === "active" && item.inventory_quantity !== null)
    .reduce((total, item) => total + (item.inventory_quantity ?? 0), 0);
  const manualPaused = executions.filter(
    (item) => item.status === "paused" && !isPausedByInventory(item),
  );
  const visible = executions.filter((item) => {
    if (filter === "all") return true;
    if (filter === "unreported") return item.inventory_quantity === null;
    return item.status === (filter as ExecutionStatus);
  });

  return (
    <main className="inventory-page">
      <header className="overview-hero">
        <div>
          <p className="eyebrow">INVENTORY AUTOMATION · SANDBOX</p>
          <h2>库存中心</h2>
          <p>查看模拟库存、自动暂停来源和库存规则。当前库存来自页面演练或文本导入，不是真实仓库数据。</p>
        </div>
        <div className="overview-hero-actions">
          <span className="sandbox-banner">SANDBOX · 模拟库存</span>
          <button className="secondary-button" type="button" onClick={() => void load()} disabled={loading}>{loading ? "刷新中…" : "刷新库存"}</button>
        </div>
      </header>
      {error ? <div className="action-error" role="alert">{error}</div> : null}

      <section className="overview-metrics" aria-label="库存关键数量">
        <article className="overview-metric tone-blue"><span>已上报库存记录</span><strong>{reported.length}</strong><small>共 {executions.length} 个执行任务</small></article>
        <article className="overview-metric tone-green"><span>可售库存合计</span><strong>{activeStock}</strong><small>仅统计可售且已上报的记录</small></article>
        <article className="overview-metric tone-amber"><span>零库存记录</span><strong>{zeroStock.length}</strong><small>最近上报库存等于 0</small></article>
        <article className="overview-metric tone-red"><span>库存规则暂停</span><strong>{autoPaused.length}</strong><small>补货后可自动恢复</small></article>
        <article className="overview-metric tone-amber"><span>人工暂停</span><strong>{manualPaused.length}</strong><small>库存规则不会自动恢复</small></article>
      </section>

      <section className="inventory-rules-guide">
        <div><strong>规则 1</strong><span>可售商品库存为 0 → 自动暂停并读回确认</span></div>
        <div><strong>规则 2</strong><span>库存规则暂停的商品补货 → 自动恢复可售</span></div>
        <div><strong>规则 3</strong><span>人工暂停的商品补货 → 保持暂停，等待人工恢复</span></div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <div><p className="eyebrow">INVENTORY LIST</p><h3>模拟库存清单</h3></div>
          <div className="inventory-filters" role="tablist" aria-label="库存筛选">
            {([["all", "全部"], ["active", "可售"], ["paused", "已暂停"], ["unreported", "未上报"] ] as Array<[InventoryFilter, string]>).map(([value, label]) => <button key={value} type="button" role="tab" aria-selected={filter === value} className={filter === value ? "active" : ""} onClick={() => setFilter(value)}>{label}</button>)}
          </div>
        </div>
        {loading ? <div className="queue-placeholder" role="status"><strong>正在读取库存记录…</strong><span>正在汇总全部 sandbox 执行任务</span></div> : null}
        {!loading && !error && executions.length === 0 ? <div className="queue-placeholder"><strong>还没有库存演练数据</strong><span>先到平台执行中心提交商品，再上报或导入模拟库存。</span></div> : null}
        {visible.length > 0 ? (
          <div className="inventory-table-wrap"><table className="inventory-table"><thead><tr><th>SKU / 商品</th><th>平台状态</th><th>模拟库存</th><th>暂停来源</th><th>外部编号</th><th>更新时间</th></tr></thead><tbody>
            {visible.map((item) => {
              const inventoryPaused = isPausedByInventory(item);
              return (
                <tr key={item.id}>
                  <td><strong>{item.sku}</strong><small>{item.listing_task_id.slice(0, 8)} · 草稿 v{item.listing_version}</small></td>
                  <td><span className={`execution-status status-${item.status}`}>{executionStatusLabel(item.status)}</span></td>
                  <td><strong className={item.inventory_quantity === 0 ? "stock-zero" : ""}>{item.inventory_quantity ?? "未上报"}</strong></td>
                  <td>{inventoryPaused ? <span className="count-chip warn">库存规则暂停</span> : item.status === "paused" ? <span className="count-chip danger">人工/其他暂停</span> : <span className="count-chip ok">非暂停</span>}</td>
                  <td><code>{item.external_id ?? "-"}</code></td>
                  <td>{formatDateTime(item.updated_at)}</td>
                </tr>
              );
            })}
          </tbody></table></div>
        ) : !loading && !error && executions.length > 0 ? <div className="check-ok">当前筛选条件下没有库存记录</div> : null}
        <div className="inventory-footer"><p>批量库存清单和单 SKU 库存规则操作在平台执行中心完成；本页面只读展示当前 sandbox 状态。</p><button className="primary-button" type="button" onClick={onOpenExecutions}>去执行中心演练库存规则</button></div>
      </section>
    </main>
  );
}
