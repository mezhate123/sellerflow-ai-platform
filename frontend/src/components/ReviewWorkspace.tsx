// 审核工作区: 对照商品原文、事实依据、可编辑英文草稿和检查报告, 并提交人工结论.
import { useState } from "react";
import {
  DATA_SOURCE_LABELS,
  draftFieldLabel,
  eventLabel,
  fieldLabel,
  formatDateTime,
  parseSearchTerms,
  sectionLabel,
} from "../format";
import type {
  FeedbackSection,
  AuthUser,
  IssueAccuracyFeedbackRecord,
  IssueResolution,
  ListingDraft,
  ListingExportFormat,
  ListingTaskDetail,
  MissedIssueCategory,
  ReviewIssue,
  TaskPlanUpdateRequest,
} from "../types";
import ReviewFeedbackPanel from "./ReviewFeedbackPanel";
import ReviewAssignmentPanel from "./ReviewAssignmentPanel";
import ReviewPlanPanel from "./ReviewPlanPanel";
import TaskCommentsPanel from "./TaskCommentsPanel";
import TaskRevisionAction from "./TaskRevisionAction";
import TaskSourceRevisionAction from "./TaskSourceRevisionAction";
import TaskPlanBadges from "./TaskPlanBadges";
import StatusBadge from "./StatusBadge";
import VersionHistoryPanel from "./VersionHistoryPanel";

export type ReviewBusyAction = "save" | "approve" | "return" | "reopen" | "export" | "restore" | "resolve" | "feedback" | "assign" | "plan" | "comment" | "revision" | "source-revision" | null;

interface ReviewWorkspaceProps {
  /** 当前任务的完整详情, 包含当前稿、AI 原稿和操作历史. */
  detail: ListingTaskDetail;
  /** 运营正在编辑的草稿副本, 保存前不改动服务端数据. */
  draft: ListingDraft;
  /** 搜索词输入框文本, 允许输入逗号作为分隔符. */
  searchTermsText: string;
  /** 当前操作人, 用于保存修改和审核留痕. */
  operator: string;
  /** 当前可信登录用户, 用于限制可见的负责人操作. */
  currentUser: AuthUser;
  /** 审核意见, 退回修改时必填. */
  comment: string;
  /** 当前正在执行的写操作. */
  busy: ReviewBusyAction;
  /** 是否存在尚未保存的草稿修改. */
  dirty: boolean;
  /** 最近一次操作失败的中文信息. */
  actionError: string | null;
  /** 草稿内容改变时通知父组件更新待保存状态. */
  onDraftChange: (draft: ListingDraft) => void;
  /** 搜索词输入文本改变. */
  onSearchTermsTextChange: (value: string) => void;
  /** 当前操作人改变. */
  onOperatorChange: (value: string) => void;
  /** 审核意见改变. */
  onCommentChange: (value: string) => void;
  /** 保存人工修改稿. */
  onSave: () => void;
  /** 审核通过, 形成内部定稿. */
  onApprove: () => void;
  /** 退回修改. */
  onReturn: () => void;
  /** 填写原因后把已退回任务重新打开修订. */
  onReopen: () => void;
  /** 下载已批准定稿的 JSON 或 CSV 交接文件. */
  onExport: (format: ListingExportFormat) => void;
  /** 把历史版本恢复成新的待审核草稿并重算检查. */
  onRestoreVersion: (version: number, reason: string) => Promise<boolean>;
  /** 分配、认领或取消负责人. */
  onAssign: (assigneeUserId: string | null, reason: string) => Promise<boolean>;
  /** 调整优先级、截止时间或取消截止. */
  onUpdatePlan: (input: TaskPlanUpdateRequest) => Promise<boolean>;
  onAddComment: (body: string) => Promise<boolean>;
  onResolveComment: (commentId: number, note: string) => Promise<boolean>;
  onCreateRevision: (reason: string, newSku: string | null) => Promise<boolean>;
  /** 用更新后的商品资料派生新任务. */
  onCreateSourceRevision: (input: {
    reason: string;
    productName: string;
    sourceText: string;
    newSku: string | null;
  }) => Promise<boolean>;
  /** 打开来源任务详情, 用于谱系跳转. */
  onOpenTask: (taskId: string) => void;
  /** 记录当前版本某条问题的接受风险或不适用结论. */
  onResolveIssue: (issueId: string, decision: IssueResolution["decision"], reason: string) => void;
  /** 反馈一条检查问题是否有效或属于误报. */
  onClassifyIssue: (
    issueId: string,
    classification: IssueAccuracyFeedbackRecord["classification"],
    note: string,
  ) => Promise<boolean>;
  /** 记录当前规则没有发现的疑似漏报. */
  onReportMissedIssue: (input: {
    category: MissedIssueCategory;
    section: FeedbackSection;
    excerpt: string;
    note: string;
  }) => Promise<boolean>;
}

/** 显示商品事实、草稿编辑器、检查报告、审核动作和操作历史的完整工作区. */
export default function ReviewWorkspace({
  detail,
  draft,
  searchTermsText,
  operator,
  currentUser,
  comment,
  busy,
  dirty,
  actionError,
  onDraftChange,
  onSearchTermsTextChange,
  onOperatorChange,
  onCommentChange,
  onSave,
  onApprove,
  onReturn,
  onReopen,
  onExport,
  onRestoreVersion,
  onAssign,
  onUpdatePlan,
  onAddComment,
  onResolveComment,
  onCreateRevision,
  onCreateSourceRevision,
  onOpenTask,
  onResolveIssue,
  onClassifyIssue,
  onReportMissedIssue,
}: ReviewWorkspaceProps) {
  const isPending = detail.status === "needs_review";
  const editable = isPending && busy === null;
  const hasOperator = operator.trim().length > 0;
  const canReview = editable && !dirty && hasOperator;
  const issues = detail.review.issues ?? [];
  const resolutions = detail.issue_resolutions ?? [];
  const resolvedIds = new Set(resolutions.map((item) => item.issue_id));
  const unresolvedBlocking = issues.filter((issue) => issue.severity === "blocking" && !resolvedIds.has(issue.id));
  const canApprove = canReview && unresolvedBlocking.length === 0;
  // 创建事件保留来源任务与版本, 供详情页展示谱系并跳回来源任务.
  const lineageEvent = detail.history.find((event) => event.revision_of_task_id);

  /** 修改标题文本, 保留原有事实引用关系. */
  function changeTitle(text: string) {
    onDraftChange({ ...draft, title: { ...draft.title, text } });
  }

  /** 修改指定卖点文本, 保留该卖点的事实引用. */
  function changeKeyPoint(index: number, text: string) {
    onDraftChange({
      ...draft,
      key_points: draft.key_points.map((point, pointIndex) =>
        pointIndex === index ? { ...point, text } : point,
      ),
    });
  }

  /** 修改商品描述文本, 保留原有事实引用关系. */
  function changeDescription(text: string) {
    onDraftChange({ ...draft, description: { ...draft.description, text } });
  }

  /** 接受逗号分隔的关键词文本, 同时更新草稿中的搜索词数组. */
  function changeSearchTerms(value: string) {
    onSearchTermsTextChange(value);
    onDraftChange({ ...draft, search_terms: parseSearchTerms(value) });
  }

  /** 修改指定属性的名称或值, 保留其事实引用. */
  function changeAttribute(index: number, field: "name" | "value", value: string) {
    onDraftChange({
      ...draft,
      attributes: draft.attributes.map((attribute, attributeIndex) =>
        attributeIndex === index ? { ...attribute, [field]: value } : attribute,
      ),
    });
  }

  return (
    <article className="review-workspace" aria-labelledby="task-title">
      <header className="task-header">
        <div className="task-heading">
          <p className="eyebrow">REVIEW TASK · {detail.id.slice(0, 8).toUpperCase()}</p>
          <h2 id="task-title">{detail.product_name}</h2>
          <div className="task-header-meta">
            <span className="sku-chip">{detail.sku}</span>
            <span className={`source-chip source-${detail.data_source}`}>
              {DATA_SOURCE_LABELS[detail.data_source]}
              {detail.trial_cohort ? ` · ${detail.trial_cohort}` : ""}
            </span>
            <StatusBadge status={detail.status} />
            <TaskPlanBadges
              priority={detail.priority}
              dueAt={detail.due_at}
              isOverdue={detail.is_overdue}
              status={detail.status}
            />
            <span>当前版本 v{detail.current_version}</span>
            <span>生成模型 {detail.generator_model}</span>
          </div>
        </div>
        <div className="task-header-time">
          <span>创建 {formatDateTime(detail.created_at)}</span>
          <span>更新 {formatDateTime(detail.updated_at)}</span>
        </div>
      </header>

      {lineageEvent ? (
        <div className="decision-banner lineage-banner" role="note">
          <strong>
            {lineageEvent.revision_kind === "source_update" ? "商品资料更新派生任务" : "定稿复制修订任务"}
          </strong>
          <span>
            派生自任务 {lineageEvent.revision_of_task_id?.slice(0, 8).toUpperCase()}
            {lineageEvent.revision_of_version ? ` 第 v${lineageEvent.revision_of_version} 版` : ""}
            {lineageEvent.comment ? ` · ${lineageEvent.comment}` : ""}
          </span>
          <button
            className="secondary-button"
            type="button"
            onClick={() => onOpenTask(lineageEvent.revision_of_task_id ?? "")}
            disabled={busy !== null}
          >
            查看来源任务
          </button>
        </div>
      ) : null}

      <div className="source-revision-entry">
        <TaskSourceRevisionAction
          key={detail.id}
          currentName={detail.source.product_name}
          currentSourceText={detail.source.source_text}
          busy={busy !== null}
          onCreate={onCreateSourceRevision}
        />
      </div>

      {detail.status === "approved" ? (
        <div className="decision-banner approved" role="status">
          <strong>已通过 · 内部定稿版本 v{detail.approved_version}</strong>
          <span>
            审核人 {detail.reviewer_name ?? "-"} · {formatDateTime(detail.reviewed_at)}
          </span>
          {detail.review_comment ? <p>审核意见：{detail.review_comment}</p> : null}
          <div className="export-actions">
            <button className="secondary-button" type="button" onClick={() => onExport("json")} disabled={busy !== null}>
              {busy === "export" ? "正在准备…" : "下载 JSON"}
            </button>
            <button className="secondary-button" type="button" onClick={() => onExport("csv")} disabled={busy !== null}>
              下载 CSV
            </button>
            <TaskRevisionAction busy={busy !== null} onCreate={onCreateRevision} />
          </div>
          <small>导出只包含内部定稿内容和必要审核信息，不含供应商原始资料或操作历史；不会提交到亚马逊。</small>
        </div>
      ) : null}

      {detail.status === "returned" ? (
        <div className="decision-banner returned" role="status">
          <strong>已退回修改</strong>
          <span>
            审核人 {detail.reviewer_name ?? "-"} · {formatDateTime(detail.reviewed_at)}
          </span>
          <p>退回原因：{detail.review_comment ?? "-"}</p>
          <small>可填写重开原因继续修订；原退回意见和处理人仍保留在操作历史中。</small>
        </div>
      ) : null}

      {detail.status === "returned" ? (
        <section className="decision-panel reopen-panel" aria-labelledby="reopen-heading">
          <div className="decision-fields">
            <div>
              <h3 id="reopen-heading">重新打开修订</h3>
              <label className="compact-label" htmlFor="reopen-reason">重开原因（至少 2 个字符）</label>
              <textarea
                id="reopen-reason"
                value={comment}
                onChange={(event) => onCommentChange(event.target.value)}
                disabled={busy !== null}
                maxLength={2000}
                rows={3}
                placeholder="例如：供应商已补充包装清单，需要修订卖点和描述后重新审核。"
              />
            </div>
            <div className="decision-hint">
              重开会把任务放回待审核队列，当前草稿仍是 v{detail.current_version}；修改会另存为新版本。
              当前操作人：{operator || "未识别"}。
            </div>
          </div>
          <div className="decision-actions">
            <div className="decision-hint">重开原因、操作人、版本和时间都会写入操作历史。</div>
            <div className="decision-buttons">
              <button
                className="primary-button"
                type="button"
                onClick={onReopen}
                disabled={!hasOperator || busy !== null || comment.trim().length < 2}
              >
                {busy === "reopen" ? "正在重新打开…" : "重新打开修订"}
              </button>
            </div>
          </div>
        </section>
      ) : null}

      {actionError ? (
        <div className="action-error" role="alert">
          {actionError}
        </div>
      ) : null}

      <ReviewPlanPanel detail={detail} busy={busy !== null} onUpdatePlan={onUpdatePlan} />

      <ReviewAssignmentPanel detail={detail} currentUser={currentUser} busy={busy !== null} onAssign={onAssign} />

      <div className="review-grid">
        <section className="panel source-panel" aria-labelledby="source-heading">
          <div className="panel-head">
            <div>
              <p className="eyebrow">SOURCE OF TRUTH</p>
              <h3 id="source-heading">原始资料与事实依据</h3>
            </div>
            <span className="panel-count">{detail.facts.length} 条事实</span>
          </div>

          <div className="source-box">
            <h4>供应商原始资料</h4>
            <p className="source-name">{detail.source.product_name}</p>
            <pre>{detail.source.source_text}</pre>
          </div>

          <div className="facts-list">
            <h4>AI 提取的商品事实</h4>
            {detail.facts.map((fact, index) => (
              <div className="fact-card" key={`${fact.field}-${index}`}>
                <div className="fact-title">
                  <strong>{fieldLabel(fact.field)}</strong>
                  <code>{fact.field}</code>
                </div>
                <p className="fact-value">{fact.value}</p>
                <blockquote>
                  <span>原文依据</span>
                  {fact.evidence}
                </blockquote>
              </div>
            ))}
          </div>
        </section>

        <section className="panel editor-panel" aria-labelledby="editor-heading">
          <div className="panel-head">
            <div>
              <p className="eyebrow">AMAZON US · ENGLISH DRAFT</p>
              <h3 id="editor-heading">英文上架草稿</h3>
            </div>
            {dirty ? <span className="dirty-badge">有未保存修改</span> : null}
          </div>

          <div className="editor-field">
            <div className="field-label-row">
              <label htmlFor="draft-title">商品标题</label>
              <SourceFields fields={draft.title.source_fields} />
            </div>
            <textarea
              id="draft-title"
              className="title-input"
              value={draft.title.text}
              onChange={(event) => changeTitle(event.target.value)}
              disabled={!editable}
              rows={3}
            />
          </div>

          <div className="editor-field">
            <div className="field-label-row">
              <span className="field-label">五点卖点</span>
              <span className="field-hint">每条卖点保留原事实引用，可修改表达</span>
            </div>
            <div className="key-points-editor">
              {draft.key_points.map((point, index) => (
                <div className="key-point-row" key={index}>
                  <span className="point-number">{index + 1}</span>
                  <div className="key-point-content">
                    <textarea
                      aria-label={`卖点 ${index + 1}`}
                      value={point.text}
                      onChange={(event) => changeKeyPoint(index, event.target.value)}
                      disabled={!editable}
                      rows={2}
                    />
                    <SourceFields fields={point.source_fields} />
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="editor-field">
            <div className="field-label-row">
              <label htmlFor="draft-description">商品描述</label>
              <SourceFields fields={draft.description.source_fields} />
            </div>
            <textarea
              id="draft-description"
              value={draft.description.text}
              onChange={(event) => changeDescription(event.target.value)}
              disabled={!editable}
              rows={7}
            />
          </div>

          <div className="editor-field">
            <div className="field-label-row">
              <label htmlFor="draft-search-terms">搜索关键词建议</label>
              <span className="field-hint">用逗号或换行分隔</span>
            </div>
            <textarea
              id="draft-search-terms"
              value={searchTermsText}
              onChange={(event) => changeSearchTerms(event.target.value)}
              disabled={!editable}
              rows={3}
            />
          </div>

          <div className="editor-field">
            <div className="field-label-row">
              <span className="field-label">结构化属性建议</span>
              <span className="field-hint">属性值应保持与商品事实一致</span>
            </div>
            <div className="attributes-editor">
              {draft.attributes.map((attribute, index) => (
                <div className="attribute-row" key={`${attribute.name}-${index}`}>
                  <input
                    aria-label={`属性 ${index + 1} 名称`}
                    className="attribute-name-input"
                    value={attribute.name}
                    onChange={(event) => changeAttribute(index, "name", event.target.value)}
                    disabled={!editable}
                  />
                  <input
                    aria-label={`属性 ${index + 1} 值`}
                    value={attribute.value}
                    onChange={(event) => changeAttribute(index, "value", event.target.value)}
                    disabled={!editable}
                  />
                  <SourceFields fields={attribute.source_fields} />
                </div>
              ))}
            </div>
          </div>

          <details className="original-draft">
            <summary>查看 AI 原始草稿（版本 1）</summary>
            <div className="original-draft-body">
              <p className="original-label">原标题</p>
              <p>{detail.original_draft.title.text}</p>
              <p className="original-label">原检查问题</p>
              <p>
                缺失字段 {detail.original_review.missing_fields.length} 个，风险表达{" "}
                {detail.original_review.risk_findings.length} 条。AI 原稿始终保留，人工修改另存为新版本。
              </p>
            </div>
          </details>
        </section>

        <aside className="panel report-panel" aria-labelledby="report-heading">
          <div className="panel-head">
            <div>
              <p className="eyebrow">DETERMINISTIC CHECKS</p>
              <h3 id="report-heading">检查报告</h3>
            </div>
            <span className="panel-count">按当前版本 v{detail.current_version}</span>
          </div>

          <div className="report-section">
            <h4>缺失的核心字段</h4>
            {detail.review.missing_fields.length === 0 ? (
              <div className="check-ok">通用核心字段齐全</div>
            ) : (
              <ul className="missing-list">
                {detail.review.missing_fields.map((field) => (
                  <li key={field}>
                    <span>{fieldLabel(field)}</span>
                    <code>{field}</code>
                  </li>
                ))}
              </ul>
            )}
            <p className="report-note">缺失提示只针对通用核心字段，不能替代亚马逊类目必填项审核。</p>
          </div>

          <div className="report-section">
            <h4>风险文案提示</h4>
            {detail.review.risk_findings.length === 0 ? (
              <div className="check-ok">当前规则未发现风险表达</div>
            ) : (
              <div className="risk-list">
                {detail.review.risk_findings.map((finding, index) => (
                  <div className="risk-card" key={`${finding.code}-${index}`}>
                    <div className="risk-head">
                      <span>{sectionLabel(finding.section)}</span>
                      <code>{finding.phrase}</code>
                    </div>
                    <p>{finding.message}</p>
                  </div>
                ))}
              </div>
            )}
            <p className="report-note">风险提示只用于辅助人工判断，不构成平台合规结论。</p>
          </div>

          <div className="report-section issue-resolution-section">
            <h4>逐项处理检查问题</h4>
            {issues.length === 0 ? <div className="check-ok">当前版本没有需要处理的检查问题</div> : null}
            {issues.map((issue) => <IssueResolutionCard key={issue.id} issue={issue} resolution={resolutions.find((item) => item.issue_id === issue.id)} disabled={!isPending || busy !== null || dirty} onResolve={onResolveIssue} />)}
            {unresolvedBlocking.length > 0 ? <div className="action-error" role="status">仍有 {unresolvedBlocking.length} 条阻断问题，处理后才能通过。</div> : null}
          </div>

          <ReviewFeedbackPanel
            detail={detail}
            busy={busy !== null}
            onClassifyIssue={onClassifyIssue}
            onReportMissed={onReportMissedIssue}
          />

          <div className="review-principle">
            <strong>人工审核是必经步骤</strong>
            <p>请确认标题、卖点、属性和原文资料一致，再选择通过或退回。</p>
          </div>
        </aside>
      </div>

      {isPending ? (
        <section className="decision-panel" aria-labelledby="decision-heading">
          <div className="decision-fields">
            <div>
              <h3 id="decision-heading">人工审核与定稿</h3>
              <label className="compact-label" htmlFor="operator-name">当前操作人（记录到审计历史）</label>
              <input
                id="operator-name"
                value={operator}
                onChange={(event) => onOperatorChange(event.target.value)}
                disabled={busy !== null}
                maxLength={100}
                placeholder="请输入姓名或工号"
              />
            </div>
            <div>
              <label className="compact-label" htmlFor="review-comment">审核意见（退回时必填）</label>
              <textarea
                id="review-comment"
                value={comment}
                onChange={(event) => onCommentChange(event.target.value)}
                disabled={busy !== null}
                maxLength={2000}
                rows={3}
                placeholder="例如：标题和卖点已核对；缺少包装清单，退回供应商补充。"
              />
            </div>
          </div>
          <div className="decision-actions">
            <div className="decision-hint">
              {dirty ? "草稿有未保存修改，请先保存再提交审核结论。" : "审核通过只形成内部定稿，不会写入真实店铺。"}
            </div>
            <div className="decision-buttons">
              <button
                className="secondary-button"
                type="button"
                onClick={onSave}
                disabled={!editable || !dirty || !hasOperator || busy !== null}
              >
                {busy === "save" ? "正在保存…" : "保存修改"}
              </button>
              <button
                className="return-button"
                type="button"
                onClick={onReturn}
                disabled={!canReview || busy !== null}
              >
                {busy === "return" ? "正在退回…" : "退回修改"}
              </button>
              <button
                className="approve-button"
                type="button"
                onClick={onApprove}
                disabled={!canApprove || busy !== null}
              >
                {busy === "approve" ? "正在提交…" : "通过并形成内部定稿"}
              </button>
            </div>
          </div>
        </section>
      ) : null}

      <VersionHistoryPanel
        taskId={detail.id}
        currentVersion={detail.current_version}
        taskStatus={detail.status}
        refreshToken={`${detail.current_version}:${detail.history.length}`}
        onRestoreVersion={onRestoreVersion}
      />

      <TaskCommentsPanel detail={detail} currentUser={currentUser} busy={busy !== null} onAdd={onAddComment} onResolve={onResolveComment} />

      <section className="history-panel" aria-labelledby="history-heading">
        <div className="panel-head">
          <div>
            <p className="eyebrow">AUDIT TRAIL</p>
            <h3 id="history-heading">操作历史</h3>
          </div>
          <span className="panel-count">{detail.history.length} 条记录</span>
        </div>
        <ol className="history-list">
          {detail.history.map((event) => (
            <li key={event.id} className={`history-item event-${event.event_type}`}>
              <span className="history-dot" aria-hidden="true" />
              <div className="history-content">
                <div className="history-top">
                  <strong>{event.restored_from_version ? `从 v${event.restored_from_version} 恢复为新稿` : eventLabel(event.event_type)}</strong>
                  <span>{formatDateTime(event.occurred_at)}</span>
                </div>
                <p>
                  {event.actor} · 版本 v{event.version}
                  {event.changed_fields.length > 0
                    ? ` · 修改字段：${event.changed_fields.map(draftFieldLabel).join("、")}`
                    : ""}
                </p>
                {event.comment ? <blockquote>{event.comment}</blockquote> : null}
              </div>
            </li>
          ))}
        </ol>
      </section>
    </article>
  );
}

interface IssueResolutionCardProps {
  /** 当前版本需要审核人判断的一条问题. */
  issue: ReviewIssue;
  /** 已记录的处理结论; 未处理时为空. */
  resolution: IssueResolution | undefined;
  /** 草稿未保存或任务关闭时禁止修改问题结论. */
  disabled: boolean;
  /** 提交接受风险或不适用及必填理由. */
  onResolve: (issueId: string, decision: IssueResolution["decision"], reason: string) => void;
}

/** 展示单条问题的严重级别、建议和可审计处理结论. */
function IssueResolutionCard({ issue, resolution, disabled, onResolve }: IssueResolutionCardProps) {
  const [decision, setDecision] = useState<IssueResolution["decision"]>("accepted_risk");
  const [reason, setReason] = useState("");

  if (resolution) {
    return (
      <article className={`issue-card resolved severity-${issue.severity}`}>
        <div className="risk-head"><span>{issue.severity === "blocking" ? "阻断" : "警告"}</span><code>{issue.rule_code}</code></div>
        <strong>{issue.message}</strong><p>{issue.suggestion}</p>
        <div className="check-ok">已标记{resolution.decision === "accepted_risk" ? "接受风险" : "不适用"} · {resolution.actor} · {formatDateTime(resolution.resolved_at)}</div>
        <small>理由：{resolution.reason}</small>
      </article>
    );
  }
  return (
    <article className={`issue-card severity-${issue.severity}`}>
      <div className="risk-head"><span>{issue.severity === "blocking" ? "阻断" : "警告"}</span><code>{issue.rule_code}</code></div>
      <strong>{issue.message}</strong>{issue.excerpt ? <code>{issue.excerpt}</code> : null}<p>{issue.suggestion}</p>
      <label><span>处理结论</span><select value={decision} onChange={(event) => setDecision(event.target.value as IssueResolution["decision"])} disabled={disabled}><option value="accepted_risk">接受风险</option><option value="not_applicable">不适用</option></select></label>
      <label><span>处理理由（至少 2 个字符）</span><textarea value={reason} onChange={(event) => setReason(event.target.value)} disabled={disabled} rows={2} maxLength={1000} /></label>
      <button className="secondary-button" type="button" disabled={disabled || reason.trim().length < 2} onClick={() => onResolve(issue.id, decision, reason.trim())}>保存处理结论</button>
    </article>
  );
}

interface SourceFieldsProps {
  /** 草稿字段引用的事实名称. */
  fields: string[];
}

/** 显示一段文案引用了哪些商品事实, 用中文名称降低阅读门槛. */
function SourceFields({ fields }: SourceFieldsProps) {
  return (
    <span className="source-fields" aria-label="事实引用">
      {fields.map((field) => (
        <span className="fact-ref" key={field} title={`事实字段: ${field}`}>
          {fieldLabel(field)}
        </span>
      ))}
    </span>
  );
}
