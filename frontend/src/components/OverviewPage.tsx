// 运营总览: 用现有审核任务和执行记录计算全流程待办, 作为各业务页面的统一入口.
import { useEffect, useState } from "react";

import { getErrorMessage, getMyWork, getReviewMetrics, listExecutions, listListingTasks } from "../api";
import { executionStatusLabel, formatDateTime } from "../format";
import type { ExecutionDetail, ListingTaskSummary, PersonalWorkSummary, ReviewMetricsSummary, TaskStatus } from "../types";
import StatusBadge from "./StatusBadge";
import TaskPlanBadges from "./TaskPlanBadges";

interface OverviewPageProps {
  /** 跳转到审核工作台并指定审核状态筛选. */
  onOpenReview: (filter: TaskStatus) => void;
  /** 直接打开指定审核任务. */
  onOpenTask: (taskId: string) => void;
  /** 跳转到平台执行中心. */
  onOpenExecutions: () => void;
  /** 跳转到库存中心. */
  onOpenInventory: () => void;
  /** 跳转到跨领域只读审计中心. */
  onOpenAudit: () => void;
}

const ATTENTION_STATUSES = new Set(["submitting", "pausing", "resuming", "reconciling", "failed"]);

/** 展示端到端运营流程、关键数量和需要处理的异常. */
export default function OverviewPage({ onOpenReview, onOpenTask, onOpenExecutions, onOpenInventory, onOpenAudit }: OverviewPageProps) {
  const [tasks, setTasks] = useState<ListingTaskSummary[]>([]);
  const [executions, setExecutions] = useState<ExecutionDetail[]>([]);
  const [metrics, setMetrics] = useState<ReviewMetricsSummary | null>(null);
  const [myWork, setMyWork] = useState<PersonalWorkSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  /** 并行读取全部审核摘要和平台执行记录, 汇总页面指标. */
  async function load() {
    setLoading(true);
    setError(null);
    try {
      const [taskPage, executionPage, reviewMetrics, personalWork] = await Promise.all([
        listListingTasks(null, { limit: 100, offset: 0 }),
        listExecutions(100, 0),
        getReviewMetrics(),
        getMyWork(),
      ]);
      setTasks(taskPage.items);
      setExecutions(executionPage.items);
      setMetrics(reviewMetrics);
      setMyWork(personalWork);
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  const pendingReview = tasks.filter((task) => task.status === "needs_review");
  const approved = tasks.filter((task) => task.status === "approved");
  const waitingExecution = approved.filter(
    (task) => !executions.some((item) => item.listing_task_id === task.id && item.status !== "failed"),
  );
  const active = executions.filter((item) => item.status === "active");
  const paused = executions.filter((item) => item.status === "paused");
  const attention = executions.filter((item) => ATTENTION_STATUSES.has(item.status));
  const autoPaused = paused.filter((item) => item.paused_by_inventory);

  return (
    <main className="overview-page">
      <header className="overview-hero">
        <div>
          <p className="eyebrow">OPERATIONS OVERVIEW</p>
          <h2>运营总览</h2>
          <p>从商品资料、AI 起草、人工审核到平台执行与库存规则，一页看清当前待办和异常。</p>
        </div>
        <div className="overview-hero-actions">
          <span className="sandbox-banner">当前执行：SANDBOX 模拟平台</span>
          <button className="secondary-button" type="button" onClick={onOpenAudit}>打开审计中心</button>
          <button className="secondary-button" type="button" onClick={() => void load()} disabled={loading}>
            {loading ? "刷新中…" : "刷新数据"}
          </button>
        </div>
      </header>

      {error ? <div className="action-error" role="alert">{error}</div> : null}

      <section className="overview-metrics" aria-label="关键运营数量">
        <Metric label="待人工审核" value={pendingReview.length} hint="等待运营核对和修改" tone="amber" />
        <Metric label="已定稿待执行" value={waitingExecution.length} hint="审核通过但尚未提交平台" tone="blue" />
        <Metric label="沙箱可售中" value={active.length} hint="模拟平台状态 active" tone="green" />
        <Metric label="已暂停" value={paused.length} hint={`其中库存规则暂停 ${autoPaused.length}`} tone="red" />
        <Metric label="需要关注" value={attention.length} hint="待对账、处理中或失败" tone="amber" />
      </section>

      <section className="panel personal-work-panel" aria-label="我的工作台">
        <div className="panel-head"><div><p className="eyebrow">MY WORK</p><h3>分给我的待办与协作提醒</h3></div><span className="panel-count">{myWork?.assigned_tasks.length ?? 0} 条任务 · {myWork?.overdue_tasks ?? 0} 条逾期 · {myWork?.urgent_tasks ?? 0} 条紧急 · {myWork?.unresolved_mentions.length ?? 0} 条 @ 提醒</span></div>
        <div className="personal-sla-summary" aria-label="我的任务计划风险">
          <span className={myWork?.overdue_tasks ? "sla-count overdue" : "sla-count"}>逾期 {myWork?.overdue_tasks ?? 0}</span>
          <span className={myWork?.urgent_tasks ? "sla-count urgent" : "sla-count"}>紧急 {myWork?.urgent_tasks ?? 0}</span>
          <small>任务已按逾期、优先级和截止时间由近到远排列。</small>
        </div>
        <div className="personal-work-grid">
          <div><h4>分配给我的任务</h4>
            {myWork && myWork.assigned_tasks.length > 0 ? myWork.assigned_tasks.map((item) => <button key={item.task_id} className={item.is_overdue ? "personal-work-item overdue" : "personal-work-item"} type="button" onClick={() => onOpenTask(item.task_id)}><strong>{item.sku} · {item.product_name}</strong><span><StatusBadge status={item.status} /> v{item.current_version}</span><TaskPlanBadges priority={item.priority} dueAt={item.due_at} isOverdue={item.is_overdue} status={item.status} /></button>) : <p className="report-note">当前没有分配给你的活动任务。</p>}
          </div>
          <div><h4>@ 我的未解决跟进</h4>
            {myWork && myWork.unresolved_mentions.length > 0 ? myWork.unresolved_mentions.map((item) => <button key={item.comment_id} className="personal-work-item" type="button" onClick={() => onOpenTask(item.task_id)}><strong>{item.sku} · {item.author_name}</strong><span>{item.body}</span></button>) : <p className="report-note">当前没有被 @ 的未解决事项。</p>}
            <small>未分配待审核任务：{myWork?.unassigned_pending_tasks ?? 0} 条</small>
          </div>
        </div>
      </section>

      <section className="panel review-outcomes-panel" aria-label="审核效率与质量指标">
        <div className="panel-head"><div><p className="eyebrow">M1 REAL TRIAL OUTCOMES</p><h3>真实试用效率与质量</h3></div><span className="panel-count">仅统计明确标记的真实试用任务</span></div>
        {metrics && metrics.total_tasks > 0 ? <div className="review-outcome-grid">
          <div><span>平均审核周期</span><strong>{metrics.average_cycle_seconds === null ? "待样本" : `${Math.round(metrics.average_cycle_seconds / 60)} 分钟`}</strong><small>创建到首次通过或退回</small></div>
          <div><span>人工编辑任务率</span><strong>{Math.round(metrics.human_edited_task_rate * 100)}%</strong><small>{metrics.human_edited_tasks} / {metrics.total_tasks} 个任务保存过修改</small></div>
          <div><span>每次编辑涉及字段</span><strong>{metrics.average_changed_fields_per_edit === null ? "待样本" : metrics.average_changed_fields_per_edit.toFixed(1)}</strong><small>共 {metrics.draft_edit_events} 次人工保存</small></div>
          <div><span>带风险提示任务</span><strong>{metrics.tasks_with_risk_findings}</strong><small>另有 {metrics.tasks_with_missing_fields} 个任务存在缺失字段</small></div>
          <div><span>规则误报率</span><strong>{metrics.false_positive_rate === null ? "待反馈" : `${Math.round(metrics.false_positive_rate * 100)}%`}</strong><small>{metrics.false_positive_issues} / {metrics.issue_classifications} 条已判断为误报</small></div>
          <div><span>已确认有效问题</span><strong>{metrics.confirmed_issues}</strong><small>只统计审核人明确确认的检查问题</small></div>
          <div><span>疑似漏报线索</span><strong>{metrics.missed_issue_reports}</strong><small>来自 {metrics.tasks_with_missed_issues} 个任务，待逐条评估</small></div>
        </div> : <div className="check-ok">
          真实试用样本为 0。当前库中构造样例 {metrics?.recorded_tasks_by_source.constructed_sample ?? 0} 个、测试 {metrics?.recorded_tasks_by_source.test ?? 0} 个、历史未分类 {metrics?.recorded_tasks_by_source.legacy_unclassified ?? 0} 个，均不计入真实业务指标。
        </div>}
      </section>

      <section className="overview-flow" aria-labelledby="flow-heading">
        <div className="panel-head">
          <div><p className="eyebrow">END-TO-END FLOW</p><h3 id="flow-heading">业务流程导航</h3></div>
          <span className="panel-count">共 {tasks.length} 条审核任务 · {executions.length} 条执行任务</span>
        </div>
        <div className="flow-steps">
          <article className="flow-step">
            <span className="flow-number">01</span><h4>商品资料与 AI 起草</h4>
            <p>提交 SKU、商品名称和供应商资料，AI 提取事实并生成英文草稿。</p>
            <strong>{tasks.filter((task) => task.status === "returned").length} 条已退回 · {pendingReview.length} 条待审核</strong>
            <button className="secondary-button" type="button" onClick={() => onOpenReview("needs_review")}>进入审核工作台</button>
          </article>
          <article className="flow-step">
            <span className="flow-number">02</span><h4>人工审核与定稿</h4>
            <p>对照原始资料、事实依据和检查报告，修改草稿、通过或退回。</p>
            <strong>{approved.length} 条已通过 · {pendingReview.length} 条待处理</strong>
            <button className="secondary-button" type="button" onClick={() => onOpenReview("approved")}>查看已通过</button>
          </article>
          <article className="flow-step">
            <span className="flow-number">03</span><h4>平台执行与对账</h4>
            <p>把内部定稿提交到模拟平台，读回外部编号，执行暂停、恢复或对账。</p>
            <strong>{waitingExecution.length} 条待提交 · {attention.length} 条需关注</strong>
            <button className="secondary-button" type="button" onClick={onOpenExecutions}>进入执行中心</button>
          </article>
          <article className="flow-step">
            <span className="flow-number">04</span><h4>库存规则自动化</h4>
            <p>库存为 0 自动暂停，补货只恢复规则暂停商品；支持批量 SKU 导入。</p>
            <strong>{active.length} 条可售 · {autoPaused.length} 条由库存规则暂停</strong>
            <button className="secondary-button" type="button" onClick={onOpenInventory}>进入库存中心</button>
          </article>
        </div>
      </section>

      <div className="overview-lists">
        <section className="panel">
          <div className="panel-head"><div><p className="eyebrow">TODO</p><h3>待人工审核</h3></div><span className="panel-count">{pendingReview.length} 条</span></div>
          {pendingReview.length === 0 ? <div className="check-ok">当前没有待审核任务</div> : null}
          <div className="overview-list">
            {pendingReview.slice(0, 5).map((task) => (
              <button key={task.id} type="button" className="overview-row" onClick={() => onOpenReview("needs_review")}>
                <div><strong>{task.product_name}</strong><span>{task.sku} · 草稿 v{task.current_version}</span></div>
                <div className="overview-row-right"><StatusBadge status={task.status} /><small>缺失 {task.missing_fields.length} · 风险 {task.risk_finding_count}</small></div>
              </button>
            ))}
          </div>
        </section>

        <section className="panel">
          <div className="panel-head"><div><p className="eyebrow">EXECUTION WATCH</p><h3>执行任务与异常</h3></div><span className="panel-count">{executions.length} 条</span></div>
          {executions.length === 0 ? <div className="check-ok">还没有平台执行任务</div> : null}
          <div className="overview-list">
            {executions.slice(0, 5).map((item) => (
              <button key={item.id} type="button" className="overview-row" onClick={onOpenExecutions}>
                <div><strong>{item.sku} · {executionStatusLabel(item.status)}</strong><span>{item.external_id ?? "等待平台外部编号"} · {formatDateTime(item.updated_at)}</span></div>
                <div className="overview-row-right">{ATTENTION_STATUSES.has(item.status) ? <span className="count-chip danger">需关注</span> : <span className="count-chip ok">正常</span>}</div>
              </button>
            ))}
          </div>
        </section>
      </div>
    </main>
  );
}

interface MetricProps {
  /** 指标中文名称. */
  label: string;
  /** 当前真实数量. */
  value: number;
  /** 指标解释. */
  hint: string;
  /** 卡片颜色语义. */
  tone: "amber" | "blue" | "green" | "red";
}

/** 显示单个总览指标卡. */
function Metric({ label, value, hint, tone }: MetricProps) {
  return (
    <article className={`overview-metric tone-${tone}`}>
      <span>{label}</span><strong>{value}</strong><small>{hint}</small>
    </article>
  );
}
