// 任务负责人面板: 审核员认领/释放自己, 管理员分配或改派给启用中的审核角色.
import { useEffect, useState } from "react";

import { listAuthUsers } from "../api";
import type { AuthUser, ListingTaskDetail } from "../types";

interface ReviewAssignmentPanelProps {
  detail: ListingTaskDetail;
  currentUser: AuthUser;
  busy: boolean;
  onAssign: (assigneeUserId: string | null, reason: string) => Promise<boolean>;
}

/** 展示当前负责人并给出角色允许的认领、释放或改派动作. */
export default function ReviewAssignmentPanel({ detail, currentUser, busy, onAssign }: ReviewAssignmentPanelProps) {
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [targetId, setTargetId] = useState(detail.assigned_reviewer_id ?? currentUser.id);
  const [reason, setReason] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const actionable = detail.status === "needs_review" || detail.status === "returned";

  useEffect(() => {
    setTargetId(detail.assigned_reviewer_id ?? currentUser.id);
  }, [currentUser.id, detail.assigned_reviewer_id, detail.id]);

  useEffect(() => {
    if (!actionable || currentUser.role !== "admin") {
      setUsers([]);
      return;
    }
    let cancelled = false;
    void listAuthUsers()
      .then((items) => { if (!cancelled) setUsers(items.filter((item) => item.active && (item.role === "admin" || item.role === "reviewer"))); })
      .catch(() => { if (!cancelled) setError("无法读取可分配账号"); });
    return () => { cancelled = true; };
  }, [actionable, currentUser.role]);

  /** 调用父级写接口, 成功后清空说明; 失败保留用户选择并显示提示. */
  async function submit(assignee: string | null) {
    setWorking(true);
    setError(null);
    const saved = await onAssign(assignee, reason.trim());
    setWorking(false);
    if (saved) setReason("");
    else setError("负责人更新失败，请查看页面上方错误提示");
  }

  return (
    <section className="assignment-panel" aria-label="任务负责人">
      <div>
        <strong>负责人：{detail.assigned_reviewer_name ?? "未分配"}</strong>
        <small>{detail.assigned_at ? `分配于 ${detail.assigned_at}` : "认领后可在“我的待办”中筛选"}</small>
      </div>
      {actionable ? (
        <div className="assignment-controls">
          {currentUser.role === "admin" ? (
            <select value={targetId} onChange={(event) => setTargetId(event.target.value)} disabled={busy || working} aria-label="选择负责人">
              {users.map((item) => <option key={item.id} value={item.id}>{item.display_name} · {item.role}</option>)}
            </select>
          ) : null}
          <input value={reason} onChange={(event) => setReason(event.target.value)} disabled={busy || working} maxLength={500} placeholder="分配说明（可选）" aria-label="分配说明" />
          {currentUser.role === "admin" ? (
            <button className="secondary-button" type="button" onClick={() => void submit(targetId)} disabled={busy || working || !targetId || targetId === detail.assigned_reviewer_id}>
              {detail.assigned_reviewer_id ? "改派负责人" : "分配负责人"}
            </button>
          ) : detail.assigned_reviewer_id !== currentUser.id ? (
            <button className="secondary-button" type="button" onClick={() => void submit(currentUser.id)} disabled={busy || working || detail.assigned_reviewer_id !== null}>认领给我</button>
          ) : null}
          {detail.assigned_reviewer_id && (currentUser.role === "admin" || detail.assigned_reviewer_id === currentUser.id) ? (
            <button className="ghost-button" type="button" onClick={() => void submit(null)} disabled={busy || working}>取消负责人</button>
          ) : null}
        </div>
      ) : null}
      {error ? <div className="action-error" role="alert">{error}</div> : null}
    </section>
  );
}
