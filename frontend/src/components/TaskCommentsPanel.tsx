// 任务协作区: 追加跟进备注、@ 同事，并把已处理的备注标记解决.
import { useState } from "react";

import { formatDateTime } from "../format";
import type { AuthUser, ListingTaskDetail } from "../types";

interface TaskCommentsPanelProps {
  detail: ListingTaskDetail;
  currentUser: AuthUser;
  busy: boolean;
  onAdd: (body: string) => Promise<boolean>;
  onResolve: (commentId: number, note: string) => Promise<boolean>;
}

/** 展示未解决/已解决跟进并允许有编辑权限的账号继续协作. */
export default function TaskCommentsPanel({ detail, currentUser, busy, onAdd, onResolve }: TaskCommentsPanelProps) {
  const [body, setBody] = useState("");
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [working, setWorking] = useState(false);
  const comments = detail.comments ?? [];
  const canWrite = currentUser.role === "admin" || currentUser.role === "reviewer";

  /** 保存新备注, 成功后仅清空输入框, 失败时保留内容. */
  async function add() {
    if (body.trim().length < 2 || working) return;
    setWorking(true);
    const saved = await onAdd(body.trim());
    setWorking(false);
    if (saved) setBody("");
  }

  /** 解决单条备注并保留可选处理结论. */
  async function resolve(commentId: number) {
    if (working) return;
    setWorking(true);
    await onResolve(commentId, (notes[commentId] ?? "").trim());
    setWorking(false);
  }

  return (
    <section className="history-panel comments-panel" aria-labelledby="comments-heading">
      <div className="panel-head">
        <div><p className="eyebrow">TEAM FOLLOW-UP</p><h3 id="comments-heading">跟进备注与协作</h3></div>
        <span className="panel-count">{comments.filter((item) => !item.resolved_at).length} 条未解决</span>
      </div>
      {comments.length === 0 ? <div className="check-ok">还没有跟进备注，可以记录补充资料请求或交接说明。</div> : null}
      <div className="comment-list">
        {comments.map((comment) => {
          const mentionsMe = comment.mentions.some((item) => item.user_id === currentUser.id);
          return (
            <article className={`comment-card${comment.resolved_at ? " resolved" : ""}${mentionsMe && !comment.resolved_at ? " mentions-me" : ""}`} key={comment.id}>
              <div className="comment-head">
                <strong>{comment.author_name} · v{comment.version}</strong>
                <span>{formatDateTime(comment.created_at)}</span>
              </div>
              <p>{comment.body}</p>
              {comment.mentions.length > 0 ? <div className="comment-mentions">已通知：{comment.mentions.map((item) => `@${item.display_name}`).join("、")}</div> : null}
              {comment.resolved_at ? (
                <small>已由 {comment.resolved_by_name} 解决 · {formatDateTime(comment.resolved_at)}{comment.resolution_note ? ` · ${comment.resolution_note}` : ""}</small>
              ) : canWrite ? (
                <div className="comment-resolve">
                  <input value={notes[comment.id] ?? ""} onChange={(event) => setNotes((current) => ({ ...current, [comment.id]: event.target.value }))} disabled={busy || working} maxLength={1000} placeholder="处理结论（可选）" aria-label={`解决备注 ${comment.id} 的结论`} />
                  <button className="secondary-button" type="button" onClick={() => void resolve(comment.id)} disabled={busy || working}>标记已解决</button>
                </div>
              ) : null}
            </article>
          );
        })}
      </div>
      {canWrite ? (
        <div className="comment-composer">
          <label htmlFor="new-comment">新增跟进备注，可用 @用户名 通知同事</label>
          <textarea id="new-comment" value={body} onChange={(event) => setBody(event.target.value)} disabled={busy || working} rows={3} maxLength={2000} placeholder="例如：@reviewer2 请确认包装清单是否已补充。" />
          <button className="primary-button" type="button" onClick={() => void add()} disabled={busy || working || body.trim().length < 2}>{working ? "保存中…" : "添加跟进"}</button>
        </div>
      ) : null}
    </section>
  );
}
