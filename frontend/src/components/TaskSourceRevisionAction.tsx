// 商品资料更新入口: 用修正后的名称、原文和可选新 SKU 派生新的待审核任务.
import { useState } from "react";

interface TaskSourceRevisionActionProps {
  currentName: string;
  currentSourceText: string;
  busy: boolean;
  onCreate: (input: {
    reason: string;
    productName: string;
    sourceText: string;
    newSku: string | null;
  }) => Promise<boolean>;
}

/** 展开商品资料表单并提交派生请求, 失败时保留输入供继续修正. */
export default function TaskSourceRevisionAction({
  currentName,
  currentSourceText,
  busy,
  onCreate,
}: TaskSourceRevisionActionProps) {
  const [open, setOpen] = useState(false);
  const [productName, setProductName] = useState(currentName);
  const [sourceText, setSourceText] = useState(currentSourceText);
  const [sku, setSku] = useState("");
  const [reason, setReason] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const changed =
    productName.trim() !== currentName.trim() || sourceText.trim() !== currentSourceText.trim();
  const canSubmit =
    changed &&
    reason.trim().length >= 2 &&
    productName.trim().length > 0 &&
    sourceText.trim().length > 0;

  /** 提交资料更新请求, 成功后由父组件切换到新任务. */
  async function submit() {
    if (!canSubmit || working) return;
    setWorking(true);
    setError(null);
    const saved = await onCreate({
      reason: reason.trim(),
      productName: productName.trim(),
      sourceText: sourceText.trim(),
      newSku: sku.trim() || null,
    });
    setWorking(false);
    if (!saved) setError("派生任务创建失败，请查看页面上方错误信息并修正后重试");
  }

  if (!open) {
    return (
      <button className="secondary-button" type="button" onClick={() => setOpen(true)} disabled={busy}>
        用更新商品资料派生任务
      </button>
    );
  }
  return (
    <div className="revision-task-form" role="group" aria-label="用更新商品资料派生任务">
      <strong>用修正或补充后的商品资料派生新任务</strong>
      <small>新任务会重新生成草稿并进入待审核；当前任务的状态、版本和原文保持不变。</small>
      <input
        value={productName}
        onChange={(event) => setProductName(event.target.value)}
        disabled={busy || working}
        maxLength={500}
        placeholder="商品名称"
        aria-label="派生任务商品名称"
      />
      <textarea
        value={sourceText}
        onChange={(event) => setSourceText(event.target.value)}
        disabled={busy || working}
        rows={5}
        maxLength={20000}
        placeholder="修正或补充后的商品原文"
        aria-label="派生任务商品原文"
      />
      <input
        value={sku}
        onChange={(event) => setSku(event.target.value)}
        disabled={busy || working}
        maxLength={100}
        placeholder="新 SKU（可选，默认沿用原 SKU）"
        aria-label="派生任务新 SKU"
      />
      <textarea
        value={reason}
        onChange={(event) => setReason(event.target.value)}
        disabled={busy || working}
        rows={2}
        maxLength={1000}
        placeholder="更新原因（至少 2 个字符）"
        aria-label="派生任务更新原因"
      />
      {!changed ? <small>请至少修改商品名称或商品原文中的一项。</small> : null}
      {error ? <div className="action-error" role="alert">{error}</div> : null}
      <div className="restore-version-actions">
        <button className="ghost-button" type="button" onClick={() => setOpen(false)} disabled={working || busy}>取消</button>
        <button className="primary-button" type="button" onClick={() => void submit()} disabled={working || busy || !canSubmit}>
          {working ? "生成中…" : "创建派生任务"}
        </button>
      </div>
    </div>
  );
}
