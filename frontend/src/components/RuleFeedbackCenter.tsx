// 规则反馈处置中心: 把分散在各审核任务里的误报、有效问题和漏报集中给管理员逐条处置.
import { useEffect, useState } from "react";

import { getErrorMessage, listRuleFeedback, triageRuleFeedback } from "../api";
import { formatDateTime } from "../format";
import type {
  ListingDataSource,
  MissedIssueCategory,
  RuleFeedbackDecision,
  RuleFeedbackItem,
  RuleFeedbackListResponse,
} from "../types";

interface RuleFeedbackCenterProps {
  /** 只有管理员拥有规则写权限, 审核人等角色可以查看线索但不能决定规则去向. */
  canTriage: boolean;
  /** 打开反馈来源任务, 方便管理员查看完整草稿、证据和处理历史. */
  onOpenTask: (taskId: string) => void;
}

type FeedbackStatusFilter = "open" | "triaged" | "all";

const PAGE_SIZE = 20;
const SOURCE_LABELS: Record<ListingDataSource, string> = {
  real_trial: "真实试用",
  constructed_sample: "构造样例",
  test: "测试",
  legacy_unclassified: "历史未分类",
};
const CATEGORY_LABELS: Record<MissedIssueCategory, string> = {
  missing_field: "缺失字段",
  risk_claim: "风险或合规文案",
  other: "其他问题",
};
const SECTION_LABELS: Record<string, string> = {
  source: "商品原文",
  facts: "商品事实",
  title: "标题",
  key_points: "卖点",
  description: "商品描述",
  search_terms: "搜索词",
  attributes: "结构化属性",
  other: "其他位置",
};

/** 为队列条目生成稳定 React 键, 两张反馈表的数字编号可能相同. */
function itemKey(item: RuleFeedbackItem): string {
  return `${item.feedback_kind}:${item.feedback_id}`;
}

/** 显示跨任务反馈队列、当前证据和管理员处置表单. */
export default function RuleFeedbackCenter({ canTriage, onOpenTask }: RuleFeedbackCenterProps) {
  const [status, setStatus] = useState<FeedbackStatusFilter>("open");
  const [page, setPage] = useState(0);
  const [result, setResult] = useState<RuleFeedbackListResponse | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  /** 读取指定筛选和页码; 空页自动退回上一页, 避免处置最后一条后误显示无数据. */
  async function load(nextStatus: FeedbackStatusFilter, nextPage: number) {
    setLoading(true);
    setError(null);
    try {
      let loaded = await listRuleFeedback(nextStatus, PAGE_SIZE, nextPage * PAGE_SIZE);
      if (loaded.items.length === 0 && loaded.total > 0 && nextPage > 0) {
        nextPage -= 1;
        loaded = await listRuleFeedback(nextStatus, PAGE_SIZE, nextPage * PAGE_SIZE);
        setPage(nextPage);
      }
      setResult(loaded);
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load(status, page);
  }, [status, page]);

  /** 切换队列范围后回到第一页. */
  function changeStatus(nextStatus: FeedbackStatusFilter) {
    setStatus(nextStatus);
    setPage(0);
    setNotice(null);
  }

  /** 追加管理员处置并刷新当前队列; 失败时保留理由, 可直接再次提交. */
  async function handleTriage(item: RuleFeedbackItem, decision: RuleFeedbackDecision) {
    const key = itemKey(item);
    const note = (notes[key] ?? "").trim();
    if (!canTriage || note.length < 2 || pending !== null) {
      return;
    }
    setPending(key);
    setError(null);
    setNotice(null);
    try {
      await triageRuleFeedback(item.feedback_kind, item.feedback_id, decision, note);
      setNotes((current) => ({ ...current, [key]: "" }));
      setNotice(
        decision === "accepted"
          ? "已记录：该反馈纳入后续规则评估；本次处置不会自动修改规则或审批门禁。"
          : "已记录：该反馈暂不纳入规则调整；原始线索和处置理由仍会保留。",
      );
      await load(status, page);
    } catch (caught) {
      setError(`${getErrorMessage(caught)} 处置理由已保留，可直接重试。`);
    } finally {
      setPending(null);
    }
  }

  const totalPages = result === null ? 0 : Math.max(1, Math.ceil(result.total / PAGE_SIZE));

  return (
    <main className="rule-feedback-page">
      <header className="rule-feedback-hero">
        <div>
          <p className="eyebrow">RULE QUALITY LOOP</p>
          <h2>规则反馈处置</h2>
          <p>把审核人提交的误报、有效问题和疑似漏报集中起来，由管理员决定是否进入规则评估。</p>
        </div>
        <button className="secondary-button" type="button" onClick={() => void load(status, page)} disabled={loading || pending !== null}>
          {loading ? "刷新中…" : "刷新队列"}
        </button>
      </header>

      <section className="rule-feedback-summary" aria-label="规则反馈处置概况">
        <div><span>待处置</span><strong>{result?.open_count ?? 0}</strong></div>
        <div><span>已处置</span><strong>{result?.triaged_count ?? 0}</strong></div>
        <div><span>当前筛选</span><strong>{result?.total ?? 0}</strong></div>
        <p>处置只决定线索是否进入后续规则评估，不会自动修改规则、解除阻断或改动审核结论。</p>
      </section>

      {notice ? <div className="toast" role="status"><span>{notice}</span><button type="button" onClick={() => setNotice(null)} aria-label="关闭提示">✕</button></div> : null}
      {error ? <div className="action-error" role="alert">{error}</div> : null}

      <div className="rule-feedback-toolbar">
        <div className="rule-feedback-tabs" role="tablist" aria-label="反馈处置状态">
          {([["open", "待处置"], ["triaged", "已处置"], ["all", "全部"] ] as const).map(([value, label]) => (
            <button key={value} type="button" role="tab" aria-selected={status === value} className={status === value ? "active" : ""} onClick={() => changeStatus(value)} disabled={pending !== null}>{label}</button>
          ))}
        </div>
        {!canTriage ? <span className="rule-feedback-readonly">当前角色可查看；仅管理员可记录处置结论。</span> : null}
      </div>

      {loading && result === null ? <div className="center-state"><span className="spinner large" aria-hidden="true" /><strong>正在读取规则反馈…</strong></div> : null}
      {!loading && result?.items.length === 0 ? <div className="rule-feedback-empty"><strong>当前范围没有反馈线索</strong><span>审核人在任务中提交误报、有效问题或漏报后，会出现在这里。</span></div> : null}

      <section className="rule-feedback-list" aria-label="规则反馈线索">
        {(result?.items ?? []).map((item) => {
          const key = itemKey(item);
          const note = notes[key] ?? "";
          const busy = pending !== null;
          const title = item.feedback_kind === "issue_accuracy"
            ? (item.classification === "false_positive" ? "规则误报" : "已确认有效问题")
            : `疑似漏报 · ${item.category ? CATEGORY_LABELS[item.category] : "其他问题"}`;
          return (
            <article className="rule-feedback-card" key={key}>
              <header>
                <div>
                  <div className="rule-feedback-chips">
                    <span className={`feedback-kind kind-${item.feedback_kind}`}>{title}</span>
                    <span>{SOURCE_LABELS[item.data_source]}</span>
                    <span>v{item.version}</span>
                    {item.trial_cohort ? <span>批次 {item.trial_cohort}</span> : null}
                  </div>
                  <h3>{item.sku} · {item.product_name}</h3>
                </div>
                <button className="secondary-button" type="button" onClick={() => onOpenTask(item.task_id)}>查看来源任务</button>
              </header>

              <div className="rule-feedback-evidence">
                {item.feedback_kind === "issue_accuracy" ? <code>{item.issue_id}</code> : <span>{item.section ? SECTION_LABELS[item.section] ?? item.section : "其他位置"}</span>}
                {item.excerpt ? <blockquote>{item.excerpt}</blockquote> : null}
                <p>{item.note}</p>
                <small>提交人 {item.submitted_by} · {formatDateTime(item.submitted_at)}</small>
              </div>

              {item.latest_disposition ? (
                <div className={`rule-feedback-disposition decision-${item.latest_disposition.decision}`}>
                  <strong>{item.latest_disposition.decision === "accepted" ? "已纳入规则评估" : "不纳入规则调整"}</strong>
                  <span>{item.latest_disposition.actor} · {formatDateTime(item.latest_disposition.recorded_at)}</span>
                  <p>{item.latest_disposition.note}</p>
                </div>
              ) : <div className="rule-feedback-pending">尚未处置</div>}

              {canTriage ? (
                <div className="rule-feedback-decision-form">
                  <label>
                    <span>处置理由（至少 2 个字符）</span>
                    <textarea value={note} onChange={(event) => setNotes((current) => ({ ...current, [key]: event.target.value }))} disabled={busy} rows={2} maxLength={1000} placeholder="说明是否纳入规则评估，以及依据的平台要求、商品资料或复现条件。" />
                  </label>
                  <div>
                    <button className="approve-button" type="button" disabled={busy || note.trim().length < 2} onClick={() => void handleTriage(item, "accepted")}>{pending === key ? "保存中…" : item.latest_disposition ? "改判：纳入评估" : "纳入规则评估"}</button>
                    <button className="secondary-button" type="button" disabled={busy || note.trim().length < 2} onClick={() => void handleTriage(item, "rejected")}>{pending === key ? "保存中…" : item.latest_disposition ? "改判：不纳入" : "不纳入调整"}</button>
                  </div>
                </div>
              ) : null}
            </article>
          );
        })}
      </section>

      {result && result.total > PAGE_SIZE ? (
        <div className="rule-feedback-pagination">
          <button className="secondary-button" type="button" disabled={page === 0 || pending !== null} onClick={() => setPage((current) => Math.max(0, current - 1))}>上一页</button>
          <span>第 {page + 1} / {totalPages} 页 · 共 {result.total} 条</span>
          <button className="secondary-button" type="button" disabled={page + 1 >= totalPages || pending !== null} onClick={() => setPage((current) => current + 1)}>下一页</button>
        </div>
      ) : null}
    </main>
  );
}
