// 登录页: 用 HttpOnly Cookie 会话进入受保护工作台, 不在前端保存密码或会话令牌.
import { useState, type FormEvent } from "react";

import { getErrorMessage, loginSession } from "../api";
import type { AuthSession } from "../types";

interface LoginPageProps {
  /** 登录成功后把可信用户和内存 CSRF 上下文交给工作台. */
  onLogin: (session: AuthSession) => void;
  /** 改密或管理员重置导致重新登录时显示一次性结果说明. */
  notice?: string | null;
}

/** 展示本地账号登录表单; 权限与密码校验全部由后端完成. */
export default function LoginPage({ onLogin, notice = null }: LoginPageProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  /** 提交账号密码; 失败时保留用户名但清空密码, 避免错误凭据留在受控输入中. */
  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!username.trim() || !password) {
      setError("请输入用户名和密码。");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      onLogin(await loginSession(username.trim(), password));
      setPassword("");
    } catch (caught) {
      setPassword("");
      setError(getErrorMessage(caught));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="login-page">
      <section className="login-card" aria-labelledby="login-heading">
        <div className="login-brand"><span className="brand-mark" aria-hidden="true">SF</span><div><p className="eyebrow">SELLERFLOW AI</p><h1 id="login-heading">登录运营工作台</h1></div></div>
        <p className="login-intro">使用本地账号进入。审核、执行、库存、审计和规则操作将由服务端校验角色与可信身份。</p>
        {notice ? <div className="audit-notice login-notice" role="status">{notice}</div> : null}
        <form onSubmit={(event) => void handleSubmit(event)} noValidate>
          <label><span>用户名</span><input autoComplete="username" value={username} onChange={(event) => setUsername(event.target.value)} disabled={submitting} autoFocus /></label>
          <label><span>密码</span><input type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} disabled={submitting} /></label>
          {error ? <div className="action-error" role="alert">{error}</div> : null}
          <button className="primary-button login-submit" type="submit" disabled={submitting}>{submitting ? "正在验证…" : "登录"}</button>
        </form>
        <p className="login-footnote">会话 Cookie 设置为 HttpOnly；页面只保留 CSRF 防护令牌。账号由管理员通过命令行创建，没有默认密码。</p>
      </section>
    </main>
  );
}
