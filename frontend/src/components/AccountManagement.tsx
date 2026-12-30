// 账号管理: 仅管理员可创建、启停和调整角色; 前端入口不替代后端权限校验.
import { useEffect, useState, type FormEvent } from "react";

import { createAuthUser, getErrorMessage, listAuthUsers, updateAuthUser } from "../api";
import type { AuthUser, UserRole } from "../types";

const ROLE_LABELS: Record<UserRole, string> = {
  admin: "管理员",
  reviewer: "审核",
  operator: "运营",
  auditor: "只读审计",
};

/** 展示账号清单和创建表单, 密码输入完成后立即清空且不写入页面状态之外的存储. */
export default function AccountManagement() {
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [form, setForm] = useState({ username: "", display_name: "", password: "", role: "reviewer" as UserRole });

  /** 读取全部公开账号字段. */
  async function load() {
    setLoading(true);
    setError(null);
    try { setUsers(await listAuthUsers()); } catch (caught) { setError(getErrorMessage(caught)); } finally { setLoading(false); }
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

  return (
    <main className="rules-page">
      <header className="overview-hero"><div><p className="eyebrow">IDENTITY ADMINISTRATION</p><h2>账号管理</h2><p>创建本地账号、调整角色和启停状态。所有变更由后端管理员权限保护并写入认证审计。</p></div><div className="overview-hero-actions"><span className="sandbox-banner">管理员操作 · 审计留痕</span><button className="secondary-button" type="button" onClick={() => void load()} disabled={loading}>{loading ? "读取中…" : "刷新账号"}</button></div></header>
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
      <section className="panel">
        <div className="panel-head"><div><p className="eyebrow">LOCAL ACCOUNTS</p><h3>账号清单</h3></div><span className="panel-count">{users.length} 个账号</span></div>
        <div className="inventory-table-wrap"><table className="inventory-table rule-history-table"><thead><tr><th>账号</th><th>显示名</th><th>角色</th><th>状态</th><th>创建时间</th><th>操作</th></tr></thead><tbody>
          {users.map((user) => <tr key={user.id}><td><strong>{user.username}</strong></td><td>{user.display_name}</td><td><select aria-label={`${user.username} 角色`} value={user.role} disabled={busy !== null} onChange={(event) => void changeUser(user, { role: event.target.value as UserRole })}>{Object.entries(ROLE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></td><td><span className={`count-chip ${user.active ? "ok" : "danger"}`}>{user.active ? "启用" : "停用"}</span></td><td>{new Intl.DateTimeFormat("zh-CN").format(new Date(user.created_at))}</td><td><button className={user.active ? "return-button" : "approve-button"} type="button" disabled={busy !== null} onClick={() => void changeUser(user, { active: !user.active })}>{user.active ? "停用账号" : "重新启用"}</button></td></tr>)}
        </tbody></table></div>
      </section>
    </main>
  );
}
