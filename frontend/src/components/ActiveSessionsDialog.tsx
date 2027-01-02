// 登录会话管理弹窗: 展示本人有效会话, 支持撤销单条其他会话或全部其他会话.
import { useEffect, useState } from "react";

import {
  getErrorMessage,
  listActiveSessions,
  revokeActiveSession,
  revokeOtherActiveSessions,
} from "../api";
import { formatDateTime } from "../format";
import type { ActiveSession } from "../types";

interface ActiveSessionsDialogProps {
  /** 关闭弹窗并保留当前登录会话与内存 CSRF 令牌. */
  onClose: () => void;
}

/** 只渲染公开会话字段, 不展示令牌、摘要、Cookie、CSRF 或数据库信息. */
export default function ActiveSessionsDialog({ onClose }: ActiveSessionsDialogProps) {
  const [sessions, setSessions] = useState<ActiveSession[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const busy = busyAction !== null;
  const hasOtherSessions = sessions.some((item) => !item.is_current);
  const otherOrder = new Map(
    sessions
      .filter((item) => !item.is_current)
      .map((item, index) => [item.session_id, index + 1] as const),
  );

  useEffect(() => {
    let cancelled = false;
    // 打开即读取活动会话; 组件卸载后忽略迟到响应, 避免更新已卸载界面.
    void listActiveSessions()
      .then((items) => {
        if (!cancelled) {
          setSessions(items);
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
    return () => {
      cancelled = true;
    };
  }, []);

  /** 撤销成功后重新读取列表, 让当前标记与剩余会话以服务端结论为准. */
  async function reloadSessions(): Promise<void> {
    try {
      setSessions(await listActiveSessions());
    } catch (caught) {
      setError(getErrorMessage(caught));
    }
  }

  /** 撤销单条其他会话; 失败时保留原列表并显示中文错误. */
  async function revokeOne(sessionId: string): Promise<void> {
    if (busy) {
      return;
    }
    setBusyAction(sessionId);
    setError(null);
    setNotice(null);
    try {
      const result = await revokeActiveSession(sessionId);
      setNotice(result.message);
      await reloadSessions();
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setBusyAction(null);
    }
  }

  /** 撤销其他全部会话; 固定中文结果与实际撤销数量一起展示. */
  async function revokeOthers(): Promise<void> {
    if (busy || loading) {
      return;
    }
    setBusyAction("others");
    setError(null);
    setNotice(null);
    try {
      const result = await revokeOtherActiveSessions();
      setNotice(`${result.message}（${result.revoked_count} 个）`);
      await reloadSessions();
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setBusyAction(null);
    }
  }

  return (
    <div className="modal-backdrop">
      <section
        className="modal-card active-sessions-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="active-sessions-title"
      >
        <div className="modal-head">
          <div>
            <p className="eyebrow">ACCOUNT SECURITY</p>
            <h2 id="active-sessions-title">登录会话</h2>
          </div>
          <button
            className="icon-button"
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label="关闭登录会话"
          >
            ✕
          </button>
        </div>
        <p className="modal-description">
          这里只显示当前账号仍有效的登录会话。撤销其他会话后它们需要重新登录；当前会话请使用退出登录结束。
        </p>
        {error ? (
          <div className="form-error" role="alert">
            {error}
          </div>
        ) : null}
        {notice ? (
          <div className="active-sessions-notice" role="status">
            {notice}
          </div>
        ) : null}
        <div className="active-sessions-toolbar">
          <span>共 {sessions.length} 个有效会话</span>
          <button
            className="ghost-button"
            type="button"
            onClick={() => void revokeOthers()}
            disabled={busy || loading || !hasOtherSessions}
          >
            撤销其他全部会话
          </button>
        </div>
        {loading ? (
          <div className="active-sessions-state">正在加载登录会话…</div>
        ) : sessions.length === 0 ? (
          <div className="active-sessions-state">当前没有活动登录会话</div>
        ) : (
          <ul className="active-sessions-list">
            {sessions.map((item) => (
              <li
                key={item.session_id}
                className={item.is_current ? "active-session current" : "active-session"}
              >
                <div className="active-session-meta">
                  <div className="active-session-title">
                    <strong>{item.is_current ? "当前会话" : "其他登录会话"}</strong>
                    {item.is_current ? <span className="active-session-chip">当前浏览器</span> : null}
                  </div>
                  <p>创建时间：{formatDateTime(item.created_at)}</p>
                  <p>到期时间：{formatDateTime(item.expires_at)}</p>
                </div>
                {item.is_current ? null : (
                  <button
                    className="ghost-button"
                    type="button"
                    onClick={() => void revokeOne(item.session_id)}
                    disabled={busy || loading}
                    aria-label={`撤销其他登录会话 ${otherOrder.get(item.session_id) ?? ""}`}
                  >
                    撤销
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
        <div className="modal-actions">
          <button className="ghost-button" type="button" onClick={onClose} disabled={busy}>
            关闭
          </button>
        </div>
      </section>
    </div>
  );
}
