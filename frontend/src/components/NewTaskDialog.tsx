// 新建审核任务弹窗: 填写商品资料并明确来源, 后端据此隔离真实试用和内部规则验证.
import { useState, type FormEvent } from "react";

import { getErrorMessage } from "../api";
import { THERMOS_SAMPLE } from "../sampleTask";
import type { CreateTaskInput } from "../types";

type SelectableDataSource = CreateTaskInput["data_source"];

interface NewTaskDialogProps {
  /** 关闭弹窗; 生成过程中按钮会禁用. */
  onClose: () => void;
  /** 提交给后端生成任务, 失败时由弹窗显示中文错误. */
  onCreate: (input: CreateTaskInput) => Promise<void>;
}

/** 提供 SKU、商品名称和供应商原始资料输入框的新建任务窗口. */
export default function NewTaskDialog({ onClose, onCreate }: NewTaskDialogProps) {
  const [sku, setSku] = useState("");
  const [productName, setProductName] = useState("");
  const [sourceText, setSourceText] = useState("");
  // 默认选择构造样例, 确保没有真实资料时不会被误计入真实试用指标.
  const [dataSource, setDataSource] = useState<SelectableDataSource>("constructed_sample");
  const [trialCohort, setTrialCohort] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  /** 用内置保温杯样例填充表单, 方便项目成员一键验证完整流程. */
  function fillSample() {
    setSku(THERMOS_SAMPLE.sku);
    setProductName(THERMOS_SAMPLE.product_name);
    setSourceText(THERMOS_SAMPLE.source_text);
    setDataSource("constructed_sample");
    setTrialCohort("");
    setError(null);
  }

  /** 校验三个必填输入后请求后端生成任务. */
  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!sku.trim() || !productName.trim() || !sourceText.trim()) {
      setError("请填写 SKU、商品名称和供应商原始资料。");
      return;
    }
    if (dataSource === "real_trial" && !trialCohort.trim()) {
      setError("真实试用必须填写试用批次，例如 2026-12-保温杯试点。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onCreate({
        sku: sku.trim(),
        product_name: productName.trim(),
        source_text: sourceText.trim(),
        target_marketplace: "amazon_us",
        data_source: dataSource,
        trial_cohort: dataSource === "real_trial" ? trialCohort.trim() : null,
      });
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) {
          onClose();
        }
      }}
    >
      <section className="modal-card" role="dialog" aria-modal="true" aria-labelledby="new-task-title">
        <div className="modal-head">
          <div>
            <p className="eyebrow">NEW REVIEW TASK</p>
            <h2 id="new-task-title">新建商品上架审核</h2>
          </div>
          <button
            className="icon-button"
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label="关闭新建任务窗口"
          >
            ✕
          </button>
        </div>

        <p className="modal-description">
          填写商品资料并选择真实来源。只有明确标记为真实试用的任务进入业务指标；构造样例和测试只用于内部规则验证。
        </p>

        <form className="new-task-form" onSubmit={(event) => void handleSubmit(event)}>
          <div className="form-row two-columns">
            <label>
              <span>商品 SKU</span>
              <input
                value={sku}
                onChange={(event) => setSku(event.target.value)}
                placeholder="例如 BTL-500-BLK"
                disabled={busy}
                maxLength={100}
              />
            </label>
            <label>
              <span>目标站点</span>
              <input value="Amazon 美国站 (English)" readOnly disabled />
            </label>
          </div>

          <div className="form-row two-columns">
            <label>
              <span>资料真实来源</span>
              <select
                value={dataSource}
                onChange={(event) => setDataSource(event.target.value as SelectableDataSource)}
                disabled={busy}
              >
                <option value="constructed_sample">构造样例（不计真实指标）</option>
                <option value="real_trial">真实试用（仅限获授权真实资料）</option>
                <option value="test">测试（不计真实指标）</option>
              </select>
            </label>
            {dataSource === "real_trial" ? (
              <label>
                <span>真实试用批次</span>
                <input
                  value={trialCohort}
                  onChange={(event) => setTrialCohort(event.target.value)}
                  placeholder="例如 2026-12-保温杯试点"
                  disabled={busy}
                  maxLength={100}
                />
              </label>
            ) : (
              <div className="source-guidance">
                当前选择不会进入真实试用业务指标；可继续用于规则回归和界面验证。
              </div>
            )}
          </div>

          <label>
            <span>商品名称</span>
            <input
              value={productName}
              onChange={(event) => setProductName(event.target.value)}
              placeholder="中文或英文商品名称均可"
              disabled={busy}
              maxLength={500}
            />
          </label>

          <label>
            <span>供应商原始资料</span>
            <textarea
              value={sourceText}
              onChange={(event) => setSourceText(event.target.value)}
              placeholder="粘贴品牌、材质、容量、尺寸、重量、包装清单、认证等原始资料。"
              disabled={busy}
              rows={10}
              maxLength={20000}
            />
          </label>

          {error ? <div className="form-error" role="alert">{error}</div> : null}
          {busy ? (
            <div className="generation-progress" role="status">
              <span className="spinner" aria-hidden="true" />
              AI 正在阅读资料、提取事实并起草英文页面，通常需要几秒钟…
            </div>
          ) : null}

          <div className="modal-actions">
            <button className="secondary-button" type="button" onClick={fillSample} disabled={busy}>
              填入保温杯样例
            </button>
            <div className="modal-actions-right">
              <button className="ghost-button" type="button" onClick={onClose} disabled={busy}>
                取消
              </button>
              <button className="primary-button" type="submit" disabled={busy}>
                {busy ? "正在生成…" : "生成审核草稿"}
              </button>
            </div>
          </div>
        </form>
      </section>
    </div>
  );
}
