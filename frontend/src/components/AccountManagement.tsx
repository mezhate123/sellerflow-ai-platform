// 账号管理: 仅管理员可创建、启停和调整角色; 前端入口不替代后端权限校验.
import { useEffect, useState, type FormEvent } from "react";

import { createAuthUser, getErrorMessage, listAuthUsers, resetAuthUserPassword, updateAuthUser } from "../api";
import type { AuthUser, UserRole } from "../types";

const ROLE_LABELS: Record<UserRole, string> = {
  admin: "管理员",
  reviewer: "审核",
  operator: "运营",
  auditor: "只读审计",
};

interface AccountManagementProps {
  /** 当前管理员编号; 重置入口排除本人, 修改本人必须走验证当前密码的自助改密. */
  currentUserId: string;
}

/** 展示账号清单、创建表单和管理员重置表单, 密码只在提交请求期间存在页面内存. */
export default function AccountManagement({ currentUserId }: AccountManagementProps) {
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [form, setForm] = useState({ username: "", display_name: "", password: "", role: "reviewer" as UserRole });
  const [resetTargetId, setResetTargetId] = useState("");
  const [resetPassword, setResetPassword] = useState("");
  const [resetReason, setResetReason] = useState("");
  const resetTargets = users.filter((user) => user.id !== currentUserId);
  const resetTarget = resetTargets.find((user) => user.id === resetTargetId) ?? null;

  /** 读取全部公开账号字段. */
  async function load() {
    setLoading(true);
    setError(null);
    try {
      const loaded = await listAuthUsers();
      setUsers(loaded);
      setResetTargetId((current) =>
        loaded.some((user) => user.id === current && user.id !== currentUserId)
          ? current
          : (loaded.find((user) => user.id !== currentUserId)?.id ?? ""),
      );
    } catch (caught) { setError(getErrorMessage(caught)); } finally { setLoading(false); }
  }

  useEffect(() => { void load(); }, []);

  /** 创建账号后清空包含密码的表单并重新读取服务端清单. */
  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy("create"); setError(null); setNotice(null);
    try {
      const created = await createAuthUser(form);
      setForm({ username: "", display_name: "", password: "", role: "reviewer" });
      setNotice(`账号 ${created.username} 已创建。`);
      await load();
    } catch (caught) { setError(getErrorMessage(caught)); } finally { setBusy(null); }
  }

  /** 更新单个账号的角色或启停状态, 失败时保留服务端原值等待刷新. */
  async function changeUser(user: AuthUser, update: { role?: UserRole; active?: boolean }) {
    setBusy(user.id); setError(null); setNotice(null);
    try {
      const changed = await updateAuthUser(user.id, update);
      setUsers((items) => items.map((item) => item.id === changed.id ? changed : item));
      setNotice(`账号 ${changed.username} 已更新，下一次请求起按新权限校验。`);
    } catch (caught) { setError(getErrorMessage(caught)); } finally { setBusy(null); }
  }

  /** 选择账号行的重置入口并清空上一目标遗留的敏感输入. */
  function chooseResetTarget(user: AuthUser) {
    setResetTargetId(user.id);
    setResetPassword("");
    setResetReason("");
    setError(null);
    setNotice(`已选择账号 ${user.username}, 请在“重置密码”表单中填写新密码和原因。`);
  }

  /** 管理员重置他人密码; 失败保留目标、新密码和原因输入以便修正后重试. */
  async function handleResetPassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!resetTarget) {
      setError("请选择要重置密码的其他本地账号。");
      return;
    }
    if (resetPassword.length < 12 || resetPassword.length > 128) {
      setError("新密码长度必须为 12 到 128 个字符。");
      return;
    }
    if (!resetPassword.trim()) {
      setError("新密码不能全部为空白。");
      return;
    }
    const reason = resetReason.trim();
    if (reason.length < 2) {
      setError("重置原因至少需要 2 个字符。");
      return;
    }
    setBusy(`reset:${resetTarget.id}`);
    setError(null);
    setNotice(null);
    try {
      const result = await resetAuthUserPassword(resetTarget.id, {
        new_password: resetPassword,
        reason,
      });
      setResetPassword("");
      setResetReason("");
      setNotice(result.message);
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setBusy(null);
    }
  }

  return (
    <main className="rules-page">
      <header className="overview-hero"><div><p className="eyebrow">IDENTITY ADMINISTRATION</p><h2>账号管理</h2><p>创建本地账号、调整角色和启停状态, 并为忘记密码的其他用户重置密码。所有变更由后端管理员权限保护并写入认证审计。</p></div><div className="overview-hero-actions"><span className="sandbox-banner">管理员操作 · 审计留痕</span><button className="secondary-button" type="button" onClick={() => void load()} disabled={loading}>{loading ? "读取中…" : "刷新账号"}</button></div></header>
      {error ? <div className="action-error" role="alert">{error}</div> : null}
      {notice ? <div className="audit-notice" role="status">{notice}</div> : null}
      <form className="panel" onSubmit={(event) => void handleCreate(event)} aria-label="创建账号">
        <div className="panel-head"><div><p className="eyebrow">NEW ACCOUNT</p><h3>创建账号</h3></div><span className="panel-count">密码至少 12 位，提交后立即清空</span></div>
        <div className="rule-form-grid">
          <label><span>用户名</span><input value={form.username} onChange={(event) => setForm((current) => ({ ...current, username: event.target.value }))} autoComplete="off" disabled={busy !== null} /></label>
          <label><span>显示名</span><input value={form.display_name} onChange={(event) => setForm((current) => ({ ...current, display_name: event.target.value }))} autoComplete="off" disabled={busy !== null} /></label>
          <label><span>初始密码</span><input type="password" value={form.password} onChange={(event) => setForm((current) => ({ ...current, password: event.target.value }))} autoComplete="new-password" disabled={busy !== null} /></label>
          <label><span>角色</span><select value={form.role} onChange={(event) => setForm((current) => ({ ...current, role: event.target.value as UserRole }))} disabled={busy !== null}>{Object.entries(ROLE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        </div>
        <div className="rule-form-footer"><p>新账号立即生效；账号密码只通过当前请求发送，响应和审计均不包含密码。</p><button className="primary-button" type="submit" disabled={busy !== null}>{busy === "create" ? "创建中…" : "创建账号"}</button></div>
      </form>
      <form className="panel reset-password-panel" onSubmit={(event) => void handleResetPassword(event)} aria-label="重置用户密码">
        <div className="panel-head"><div><p className="eyebrow">PASSWORD RESET</p><h3>管理员重置密码</h3></div><span className="panel-count">不可重置本人 · 原因必填</span></div>
        {resetTargets.length > 0 ? (
          <>
            <div className="rule-form-grid reset-password-grid">
              <label><span>重置目标账号</span><select value={resetTargetId} onChange={(event) => setResetTargetId(event.target.value)} disabled={busy !== null}>{resetTargets.map((user) => <option key={user.id} value={user.id}>{user.username} · {user.display_name} · {user.active ? "启用" : "停用"}</option>)}</select></label>
              <label><span>新密码</span><input type="password" value={resetPassword} onChange={(event) => setResetPassword(event.target.value)} autoComplete="new-password" maxLength={128} disabled={busy !== null} /></label>
              <label><span>重置原因</span><input value={resetReason} onChange={(event) => setResetReason(event.target.value)} maxLength={500} placeholder="例如：用户忘记密码, 已完成身份核验" disabled={busy !== null} /></label>
            </div>
            <div className="rule-form-footer">
              <p>{resetTarget?.active === false ? "目标账号当前已停用；重置后仍保持停用，直到管理员重新启用。" : "新密码至少 12 位；重置后目标全部会话会被撤销、旧登录锁定会清除，用户必须使用新密码重新登录。"}</p>
              <button className="primary-button" type="submit" disabled={busy !== null || !resetTargetId || !resetPassword || !resetReason.trim()}>{busy?.startsWith("reset:") ? "正在重置…" : "重置目标账号密码"}</button>
            </div>
          </>
        ) : <div className="check-ok">当前没有其他本地账号可重置；修改本人密码请使用页面右上角“修改密码”。</div>}
      </form>
      <section className="panel">
        <div className="panel-head"><div><p className="eyebrow">LOCAL ACCOUNTS</p><h3>账号清单</h3></div><span className="panel-count">{users.length} 个账号</span></div>
        <div className="inventory-table-wrap"><table className="inventory-table rule-history-table"><thead><tr><th>账号</th><th>显示名</th><th>角色</th><th>状态</th><th>创建时间</th><th>操作</th></tr></thead><tbody>
          {users.map((user) => <tr key={user.id}><td><strong>{user.username}</strong></td><td>{user.display_name}</td><td><select aria-label={`${user.username} 角色`} value={user.role} disabled={busy !== null} onChange={(event) => void changeUser(user, { role: event.target.value as UserRole })}>{Object.entries(ROLE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></td><td><span className={`count-chip ${user.active ? "ok" : "danger"}`}>{user.active ? "启用" : "停用"}</span></td><td>{new Intl.DateTimeFormat("zh-CN").format(new Date(user.created_at))}</td><td><div className="account-row-actions">{user.id !== currentUserId ? <button className="secondary-button" type="button" disabled={busy !== null} onClick={() => chooseResetTarget(user)}>重置密码</button> : null}<button className={user.active ? "return-button" : "approve-button"} type="button" disabled={busy !== null} onClick={() => void changeUser(user, { active: !user.active })}>{user.active ? "停用账号" : "重新启用"}</button></div></td></tr>)}
        </tbody></table></div>
      </section>
    </main>
  );
}
