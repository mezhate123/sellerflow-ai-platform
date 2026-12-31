// 已批准定稿的修订入口: 填写原因和可选新 SKU, 创建新的待审核任务.
import { useState } from "react";

interface TaskRevisionActionProps {
  busy: boolean;
  onCreate: (reason: string, newSku: string | null) => Promise<boolean>;
}

/** 展开简短表单后提交修订请求, 失败时保留输入. */
export default function TaskRevisionAction({ busy, onCreate }: TaskRevisionActionProps) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [sku, setSku] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  /** 提交修订任务并只在成功后关闭表单. */
  async function submit() {
    if (reason.trim().length < 2 || working) return;
    setWorking(true);
    setError(null);
    const saved = await onCreate(reason.trim(), sku.trim() || null);
    setWorking(false);
    if (!saved) setError("修订任务创建失败，请查看页面上方错误信息");
  }

  if (!open) return <button className="secondary-button" type="button" onClick={() => setOpen(true)} disabled={busy}>发起新修订任务</button>;
  return (
    <div className="revision-task-form" role="group" aria-label="发起新修订任务">
      <strong>从当前已批准定稿复制新任务</strong>
      <small>按当前规则重新检查并进入待审核；原定稿保持不变。</small>
      <input value={sku} onChange={(event) => setSku(event.target.value)} disabled={busy || working} maxLength={100} placeholder="新 SKU（可选，默认沿用原 SKU）" aria-label="修订任务新 SKU" />
      <textarea value={reason} onChange={(event) => setReason(event.target.value)} disabled={busy || working} rows={2} maxLength={1000} placeholder="修订原因（至少 2 个字符）" aria-label="修订原因" />
      {error ? <div className="action-error" role="alert">{error}</div> : null}
      <div className="restore-version-actions"><button className="ghost-button" type="button" onClick={() => setOpen(false)} disabled={working || busy}>取消</button><button className="primary-button" type="button" onClick={() => void submit()} disabled={working || busy || reason.trim().length < 2}>{working ? "创建中…" : "创建修订任务"}</button></div>
    </div>
  );
}
