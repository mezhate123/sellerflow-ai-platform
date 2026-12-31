// 本人改密弹窗: 校验当前密码、新密码和确认值, 成功后由父级切回重新登录.
import { useState, type FormEvent } from "react";

import { changeOwnPassword, getErrorMessage } from "../api";

interface ChangePasswordDialogProps {
  /** 关闭弹窗并保留当前登录会话. */
  onClose: () => void;
  /** 改密成功且全部会话已撤销后, 用后端结果说明切回登录页. */
  onChanged: (message: string) => void;
}

/** 展示当前密码、新密码和确认输入; 失败时保留全部输入方便用户修正. */
export default function ChangePasswordDialog({ onClose, onChanged }: ChangePasswordDialogProps) {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  /** 先做可读的前端校验, 再提交后端验证当前密码; 错误时不清空任何输入. */
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!currentPassword) {
      setError("请输入当前密码。");
      return;
    }
    if (newPassword.length < 12 || newPassword.length > 128) {
      setError("新密码长度必须为 12 到 128 个字符。");
      return;
    }
    if (!newPassword.trim()) {
      setError("新密码不能全部为空白。");
      return;
    }
    if (newPassword === currentPassword) {
      setError("新密码不能与当前密码相同。");
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("两次输入的新密码不一致。");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const result = await changeOwnPassword(currentPassword, newPassword);
      onChanged(result.message);
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop">
      <section
        className="modal-card change-password-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="change-password-title"
      >
        <div className="modal-head">
          <div>
            <p className="eyebrow">ACCOUNT SECURITY</p>
            <h2 id="change-password-title">修改密码</h2>
          </div>
          <button className="icon-button" type="button" onClick={onClose} disabled={submitting} aria-label="关闭修改密码">✕</button>
        </div>
        <p className="modal-description">必须验证当前密码。新密码至少 12 位且不能与当前密码相同；成功后本人全部会话都会撤销，需要重新登录。</p>
        <form className="new-task-form" onSubmit={(event) => void submit(event)} noValidate>
          <label>
            <span>当前密码</span>
            <input type="password" autoComplete="current-password" value={currentPassword} onChange={(event) => setCurrentPassword(event.target.value)} disabled={submitting} autoFocus />
          </label>
          <label>
            <span>新密码</span>
            <input type="password" autoComplete="new-password" value={newPassword} onChange={(event) => setNewPassword(event.target.value)} disabled={submitting} maxLength={128} />
          </label>
          <label>
            <span>确认新密码</span>
            <input type="password" autoComplete="new-password" value={confirmPassword} onChange={(event) => setConfirmPassword(event.target.value)} disabled={submitting} maxLength={128} />
          </label>
          {error ? <div className="form-error" role="alert">{error}</div> : null}
          <div className="modal-actions">
            <button className="ghost-button" type="button" onClick={onClose} disabled={submitting}>取消</button>
            <button className="primary-button" type="submit" disabled={submitting}>{submitting ? "正在修改…" : "确认修改密码"}</button>
          </div>
        </form>
      </section>
    </div>
  );
}
