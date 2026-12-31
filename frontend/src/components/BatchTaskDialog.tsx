// 批量任务弹窗: 解析多条商品资料, 选择整批来源并逐条展示生成结果.
import { useState, type FormEvent } from "react";

import { batchCreateListingTasks, getErrorMessage } from "../api";
import { parseBatchImport } from "../batchImport";
import type { BatchImportItem, BatchImportResponse, ListingDataSource } from "../types";

interface BatchTaskDialogProps {
  onClose: () => void;
  onComplete: (result: BatchImportResponse) => void;
}

type InputSource = Exclude<ListingDataSource, "legacy_unclassified">;

/** 提供批量 JSON 输入、来源选择、部分失败结果和关闭入口. */
export default function BatchTaskDialog({ onClose, onComplete }: BatchTaskDialogProps) {
  const [text, setText] = useState("");
  const [dataSource, setDataSource] = useState<InputSource>("constructed_sample");
  const [cohort, setCohort] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<BatchImportResponse | null>(null);
  const [retryItems, setRetryItems] = useState<BatchImportItem[]>([]);

  /** 发送一组已校验资料, 并根据返回结果保存仅需重试的失败项. */
  async function submitItems(items: BatchImportItem[]) {
    setBusy(true);
    try {
      const response = await batchCreateListingTasks(items);
      setResult(response);
      const failed = response.results.filter((item) => item.status === "failed").map((item) => items[item.index - 1]).filter((item): item is BatchImportItem => item !== undefined);
      setRetryItems(failed);
      onComplete(response);
    } finally { setBusy(false); }
  }

  /** 只重新提交上轮失败项, 不重复已经成功的 SKU. */
  async function retryFailed() {
    setError(null);
    try { await submitItems(retryItems); }
    catch (caught) { setError(getErrorMessage(caught)); }
  }

  /** 解析并提交整批资料; 后端逐条调用模型, 本组件只展示结果. */
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    try {
      const parsed = parseBatchImport(text);
      if (dataSource === "real_trial" && !cohort.trim()) {
        throw new Error("真实试用批量导入必须填写真实试用批次。");
      }
      const items: BatchImportItem[] = parsed.map((item) => ({
        ...item,
        target_marketplace: "amazon_us",
        data_source: dataSource,
        trial_cohort: dataSource === "real_trial" ? cohort.trim() : null,
      }));
      await submitItems(items);
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop"><section className="modal-card batch-dialog" role="dialog" aria-modal="true" aria-labelledby="batch-title">
      <div className="modal-head"><div><p className="eyebrow">BATCH IMPORT</p><h2 id="batch-title">批量导入商品审核任务</h2></div><button className="icon-button" type="button" onClick={onClose} disabled={busy} aria-label="关闭批量导入">✕</button></div>
      <form className="new-task-form" onSubmit={(event) => void submit(event)}>
        <p className="report-note">粘贴 JSON 数组、JSON Lines，或带表头的 CSV。字段为 sku、product_name、source_text；一次 1–50 条，同批 SKU 不可重复。CSV 支持引号、逗号和引号内换行。</p>
        <div className="form-row two-columns">
          <label><span>整批资料真实来源</span><select value={dataSource} onChange={(event) => setDataSource(event.target.value as InputSource)} disabled={busy}><option value="constructed_sample">构造样例（不计真实指标）</option><option value="test">测试（不计真实指标）</option><option value="real_trial">真实试用（需合法授权资料）</option></select></label>
          {dataSource === "real_trial" ? <label><span>真实试用批次</span><input value={cohort} onChange={(event) => setCohort(event.target.value)} disabled={busy} maxLength={100} /></label> : <div className="source-guidance">当前选择不会进入真实试用指标。</div>}
        </div>
        <label><span>商品资料 JSON / CSV</span><textarea value={text} onChange={(event) => setText(event.target.value)} disabled={busy} rows={12} maxLength={400000} placeholder={'sku,product_name,source_text\nBTL-1,商品名,"品牌、材质、包装清单……"'} /></label>
        {error ? <div className="form-error" role="alert">{error}</div> : null}
        {result ? <div className="batch-results" role="status"><strong>成功 {result.created_count} 条，失败 {result.failed_count} 条</strong>{result.results.map((item) => <div key={item.index} className={item.status === "created" ? "batch-result ok" : "batch-result failed"}><span>{item.index}. {item.sku}</span><span>{item.status === "created" ? `已创建 ${item.task_id?.slice(0, 8)}` : item.error}</span></div>)}{retryItems.length > 0 ? <button className="secondary-button" type="button" onClick={() => void retryFailed()} disabled={busy}>{busy ? "重试中…" : `仅重试失败的 ${retryItems.length} 条`}</button> : null}</div> : null}
        <div className="modal-actions"><button className="ghost-button" type="button" onClick={onClose} disabled={busy}>关闭</button><button className="primary-button" type="submit" disabled={busy}>{busy ? `正在逐条生成 ${text.trim() ? "…" : ""}` : "开始批量生成"}</button></div>
      </form>
    </section></div>
  );
}
