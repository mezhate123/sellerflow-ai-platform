// 审核反馈区: 把人工判断出的有效问题、误报和疑似漏报沉淀为真实规则改进样本.
import { useState } from "react";

import { formatDateTime } from "../format";
import type {
  FeedbackSection,
  IssueAccuracyFeedbackRecord,
  ListingTaskDetail,
  MissedIssueCategory,
  MissedIssueReportRecord,
} from "../types";

interface ReviewFeedbackPanelProps {
  /** 当前任务详情, 其中包含当前版本检查问题和历史反馈. */
  detail: ListingTaskDetail;
  /** 其他审核写操作进行时统一禁用反馈按钮, 避免并发提交. */
  busy: boolean;
  /** 提交有效问题或误报判断, 返回是否保存成功. */
  onClassifyIssue: (
    issueId: string,
    classification: IssueAccuracyFeedbackRecord["classification"],
    note: string,
  ) => Promise<boolean>;
  /** 提交一条疑似漏报, 返回是否保存成功. */
  onReportMissed: (input: {
    category: MissedIssueCategory;
    section: FeedbackSection;
    excerpt: string;
    note: string;
  }) => Promise<boolean>;
}

const CATEGORY_LABELS: Record<MissedIssueCategory, string> = {
  missing_field: "缺失字段",
  risk_claim: "风险或合规文案",
  other: "其他问题",
};

const SECTION_LABELS: Record<FeedbackSection, string> = {
  source: "商品原文",
  facts: "商品事实",
  title: "标题",
  key_points: "卖点",
  description: "商品描述",
  search_terms: "搜索词",
  attributes: "结构化属性",
  other: "其他位置",
};

/** 从多条不可覆盖反馈中找出某条问题的最新判断. */
function latestFeedback(
  records: IssueAccuracyFeedbackRecord[],
  issueId: string,
): IssueAccuracyFeedbackRecord | undefined {
  return records.filter((item) => item.issue_id === issueId).at(-1);
}

/** 显示逐条规则准确性反馈和疑似漏报入口; 任务关闭后仍允许复盘补充证据. */
export default function ReviewFeedbackPanel({
  detail,
  busy,
  onClassifyIssue,
  onReportMissed,
}: ReviewFeedbackPanelProps) {
  const issues = detail.review.issues ?? [];
  const feedback = detail.issue_accuracy_feedback ?? [];
  const missedReports = detail.missed_issue_reports ?? [];
  const [issueNotes, setIssueNotes] = useState<Record<string, string>>({});
  const [category, setCategory] = useState<MissedIssueCategory>("risk_claim");
  const [section, setSection] = useState<FeedbackSection>("description");
  const [excerpt, setExcerpt] = useState("");
  const [missedNote, setMissedNote] = useState("");
  const [pending, setPending] = useState<string | null>(null);

  /** 保存一条问题判断; 失败时保留说明, 用户可以直接再次提交. */
  async function classify(issueId: string, classification: IssueAccuracyFeedbackRecord["classification"]) {
    const note = (issueNotes[issueId] ?? "").trim();
    if (note.length < 2 || busy || pending !== null) {
      return;
    }
    setPending(`issue:${issueId}`);
    const saved = await onClassifyIssue(issueId, classification, note);
    setPending(null);
    if (saved) {
      setIssueNotes((current) => ({ ...current, [issueId]: "" }));
    }
  }

  /** 保存漏报线索; 成功后只清空表单, 历史记录继续从任务详情读取. */
  async function reportMissed() {
    if (missedNote.trim().length < 2 || busy || pending !== null) {
      return;
    }
    setPending("missed");
    const saved = await onReportMissed({
      category,
      section,
      excerpt: excerpt.trim(),
      note: missedNote.trim(),
    });
    setPending(null);
    if (saved) {
      setExcerpt("");
      setMissedNote("");
    }
  }

  return (
    <section className="report-section review-feedback-section" aria-labelledby="feedback-heading">
      <h4 id="feedback-heading">试用反馈与规则质量</h4>
      <p className="report-note">
        反馈只用于评估规则，不会解除阻断门禁，也不会改写草稿或审核结论。已关闭任务仍可补充误报和漏报证据。
      </p>

      {issues.length === 0 ? (
        <div className="check-ok">当前版本没有检查问题；如发现漏报，请在下方记录。</div>
      ) : (
        <div className="feedback-list">
          {issues.map((issue) => {
            const latest = latestFeedback(feedback, issue.id);
            const note = issueNotes[issue.id] ?? "";
            const issuePending = pending === `issue:${issue.id}`;
            return (
              <article className="feedback-card" key={issue.id}>
                <div className="risk-head">
                  <span>{issue.severity === "blocking" ? "阻断" : "警告"}</span>
                  <code>{issue.rule_code}</code>
                </div>
                <strong>{issue.message}</strong>
                {latest ? (
                  <div className={latest.classification === "false_positive" ? "feedback-result false-positive" : "feedback-result"}>
                    {latest.classification === "false_positive" ? "已标记为误报" : "已确认是有效问题"}
                    {" · "}{latest.actor} · {formatDateTime(latest.recorded_at)}
                    <small>{latest.note}</small>
                    {latest.latest_disposition ? (
                      <div className={`feedback-disposition decision-${latest.latest_disposition.decision}`}>
                        <strong>{latest.latest_disposition.decision === "accepted" ? "管理员已纳入规则评估" : "管理员暂不纳入规则调整"}</strong>
                        <small>{latest.latest_disposition.actor} · {formatDateTime(latest.latest_disposition.recorded_at)} · {latest.latest_disposition.note}</small>
                      </div>
                    ) : null}
                  </div>
                ) : <small>尚未判断这条规则在该商品语境下是否准确。</small>}
                <label>
                  <span>判断说明（至少 2 个字符）</span>
                  <textarea
                    value={note}
                    onChange={(event) => setIssueNotes((current) => ({ ...current, [issue.id]: event.target.value }))}
                    disabled={busy || pending !== null}
                    rows={2}
                    maxLength={1000}
                    placeholder="例如：原文确有书面检测报告；或该词在上下文中只是规格，不是风险承诺。"
                  />
                </label>
                <div className="feedback-actions">
                  <button className="secondary-button" type="button" disabled={busy || pending !== null || note.trim().length < 2} onClick={() => void classify(issue.id, "confirmed")}>
                    {issuePending ? "保存中…" : "确认有效问题"}
                  </button>
                  <button className="return-button" type="button" disabled={busy || pending !== null || note.trim().length < 2} onClick={() => void classify(issue.id, "false_positive")}>
                    标记误报
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <div className="missed-issue-form">
        <h5>记录疑似漏报</h5>
        <div className="feedback-selects">
          <label>
            <span>问题类别</span>
            <select value={category} onChange={(event) => setCategory(event.target.value as MissedIssueCategory)} disabled={busy || pending !== null}>
              {(Object.keys(CATEGORY_LABELS) as MissedIssueCategory[]).map((value) => <option value={value} key={value}>{CATEGORY_LABELS[value]}</option>)}
            </select>
          </label>
          <label>
            <span>所在位置</span>
            <select value={section} onChange={(event) => setSection(event.target.value as FeedbackSection)} disabled={busy || pending !== null}>
              {(Object.keys(SECTION_LABELS) as FeedbackSection[]).map((value) => <option value={value} key={value}>{SECTION_LABELS[value]}</option>)}
            </select>
          </label>
        </div>
        <label>
          <span>被漏掉的原文片段（有则填写）</span>
          <input value={excerpt} onChange={(event) => setExcerpt(event.target.value)} disabled={busy || pending !== null} maxLength={1000} />
        </label>
        <label>
          <span>漏报说明（至少 2 个字符）</span>
          <textarea value={missedNote} onChange={(event) => setMissedNote(event.target.value)} disabled={busy || pending !== null} rows={2} maxLength={1000} placeholder="说明为什么应提示，以及商品资料或平台要求中的依据。" />
        </label>
        <button className="secondary-button" type="button" disabled={busy || pending !== null || missedNote.trim().length < 2} onClick={() => void reportMissed()}>
          {pending === "missed" ? "保存中…" : "保存疑似漏报"}
        </button>
      </div>

      {missedReports.length > 0 ? (
        <div className="missed-report-history">
          <h5>已记录的漏报线索</h5>
          {missedReports.map((report: MissedIssueReportRecord) => (
            <article key={report.id}>
              <strong>{CATEGORY_LABELS[report.category]} · {SECTION_LABELS[report.section]} · v{report.version}</strong>
              {report.excerpt ? <code>{report.excerpt}</code> : null}
              <p>{report.note}</p>
              <small>{report.actor} · {formatDateTime(report.reported_at)}</small>
              {report.latest_disposition ? (
                <div className={`feedback-disposition decision-${report.latest_disposition.decision}`}>
                  <strong>{report.latest_disposition.decision === "accepted" ? "管理员已纳入规则评估" : "管理员暂不纳入规则调整"}</strong>
                  <small>{report.latest_disposition.actor} · {formatDateTime(report.latest_disposition.recorded_at)} · {report.latest_disposition.note}</small>
                </div>
              ) : null}
            </article>
          ))}
        </div>
      ) : null}
    </section>
  );
}
