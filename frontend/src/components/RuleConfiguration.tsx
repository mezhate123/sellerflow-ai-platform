// 规则配置: 查看并版本化 sandbox 低库存暂停规则, 不把本地操作人冒充正式审批身份.
import { useEffect, useRef, useState, type FormEvent } from "react";

import { ApiError, getErrorMessage, getInventoryRule, updateInventoryRule } from "../api";
import { formatDateTime } from "../format";
import type { InventoryRuleHistory } from "../types";

interface RuleConfigurationProps {
  /** 当前本地操作人, 用于预填并记入不可变版本, 尚未经过登录认证. */
  operator: string;
}

interface RuleForm {
  enabled: boolean;
  /** 输入框保留字符串, 提交前再严格检查非负整数. */
  threshold: string;
  actor: string;
  reason: string;
}

const EMPTY_FORM: RuleForm = { enabled: true, threshold: "0", actor: "", reason: "" };

/** 生成一次变更的幂等键, 网络失败重试同一内容时复用. */
function createRuleKey(): string {
  return typeof crypto.randomUUID === "function"
    ? `rule-${crypto.randomUUID()}`
    : `rule-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

/** 展示当前 sandbox 库存规则、更新表单与全部不可变版本. */
export default function RuleConfiguration({ operator }: RuleConfigurationProps) {
  const [history, setHistory] = useState<InventoryRuleHistory | null>(null);
  const [form, setForm] = useState<RuleForm>(EMPTY_FORM);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const pendingKey = useRef<{ signature: string; key: string } | null>(null);

  /** 读取服务端当前版本并用它初始化表单, 刷新后不保留未提交编辑. */
  async function load() {
    setLoading(true);
    setError(null);
    try {
      const response = await getInventoryRule();
      setHistory(response);
      setForm({
        enabled: response.current.enabled,
        threshold: String(response.current.threshold),
        actor: operator.trim() || response.current.actor,
        reason: response.current.reason,
      });
      pendingKey.current = null;
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    // 切换页面会重新挂载读取最新版本; operator 变化只在显式刷新时重新预填, 避免覆盖正在编辑的原因.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** 校验表单并基于当前版本追加配置; 同内容网络重试复用原幂等键. */
  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (history === null) {
      return;
    }
    const threshold = Number(form.threshold);
    const actor = form.actor.trim();
    const reason = form.reason.trim();
    if (!Number.isInteger(threshold) || threshold < 0 || threshold > 1_000_000) {
      setError("触发阈值必须是 0 到 1000000 之间的整数。");
      return;
    }
    if (!actor) {
      setError("请填写变更操作人。");
      return;
    }
    if (reason.length < 2) {
      setError("请填写至少 2 个字符的变更原因。");
      return;
    }
    const signature = JSON.stringify([history.current.version, form.enabled, threshold, actor, reason]);
    if (pendingKey.current?.signature !== signature) {
      pendingKey.current = { signature, key: createRuleKey() };
    }
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const response = await updateInventoryRule({
        expected_version: history.current.version,
        enabled: form.enabled,
        threshold,
        actor,
        reason,
        idempotency_key: pendingKey.current.key,
      });
      pendingKey.current = null;
      setHistory(response);
      setNotice(`规则已保存为 v${response.current.version}，后续库存上报将使用新配置。`);
    } catch (caught) {
      // 版本冲突说明服务端已有更新, 清掉旧键并要求刷新, 防止把重试误判为同一待提交变更.
      if (caught instanceof ApiError && caught.status === 409) {
        pendingKey.current = null;
      }
      setError(getErrorMessage(caught));
    } finally {
      setSaving(false);
    }
  }

  return (
    <main className="rules-page">
      <header className="overview-hero">
        <div>
          <p className="eyebrow">INVENTORY POLICY · SANDBOX</p>
          <h2>规则配置</h2>
          <p>版本化管理 sandbox 低库存暂停规则。配置会真实影响后续库存上报和批量导入，但不会自动重新评估历史库存。</p>
        </div>
        <div className="overview-hero-actions">
          <span className="sandbox-banner">SANDBOX · 本地试用操作人</span>
          <button className="secondary-button" type="button" onClick={() => void load()} disabled={loading || saving}>{loading ? "读取中…" : "刷新规则"}</button>
        </div>
      </header>

      {error ? <div className="action-error" role="alert">{error}</div> : null}
      {notice ? <div className="audit-notice" role="status">{notice}</div> : null}

      <section className="rules-layout">
        <article className="panel rule-current-card">
          <div className="panel-head"><div><p className="eyebrow">CURRENT POLICY</p><h3>当前规则</h3></div><span className="panel-count">{history ? `版本 v${history.current.version}` : "读取中"}</span></div>
          {history ? (
            <div className="rule-current-body">
              <div className={`rule-state ${history.current.enabled ? "enabled" : "disabled"}`}><strong>{history.current.enabled ? "规则已启用" : "规则已停用"}</strong><span>作用域：sandbox 执行任务的模拟库存</span></div>
              <dl className="rule-facts">
                <div><dt>暂停条件</dt><dd>库存 ≤ {history.current.threshold}</dd></div>
                <div><dt>恢复条件</dt><dd>库存 &gt; {history.current.threshold}，且由本规则暂停</dd></div>
                <div><dt>最近更新</dt><dd>{history.current.actor} · {formatDateTime(history.current.updated_at)}</dd></div>
                <div><dt>变更原因</dt><dd>{history.current.reason}</dd></div>
              </dl>
              <p className="rule-boundary-note">人工暂停保护不变：人工暂停的商品即使补货也不会被本规则恢复。当前操作人由本地填写，不是经认证的审批身份。</p>
            </div>
          ) : <div className="queue-placeholder"><strong>正在读取当前规则…</strong></div>}
        </article>

        <form className="panel rule-edit-card" noValidate onSubmit={(event) => void handleSubmit(event)} aria-label="更新规则配置">
          <div className="panel-head"><div><p className="eyebrow">NEW VERSION</p><h3>追加配置版本</h3></div><span className="panel-count">不会覆盖历史版本</span></div>
          <div className="rule-form-grid">
            <label><span>规则状态</span><select value={form.enabled ? "enabled" : "disabled"} onChange={(event) => setForm((current) => ({ ...current, enabled: event.target.value === "enabled" }))} disabled={saving}><option value="enabled">启用</option><option value="disabled">停用</option></select></label>
            <label><span>低库存阈值（含等于）</span><input type="number" min="0" max="1000000" step="1" value={form.threshold} onChange={(event) => setForm((current) => ({ ...current, threshold: event.target.value }))} disabled={saving} /></label>
            <label><span>变更操作人（未认证）</span><input value={form.actor} maxLength={100} onChange={(event) => setForm((current) => ({ ...current, actor: event.target.value }))} disabled={saving} /></label>
            <label className="rule-reason-field"><span>变更原因</span><textarea value={form.reason} maxLength={500} rows={4} onChange={(event) => setForm((current) => ({ ...current, reason: event.target.value }))} disabled={saving} placeholder="说明为什么调整阈值或停用规则" /></label>
          </div>
          <div className="rule-form-footer"><p>保存后生成新版本；若提交失败且内容不变，重试会复用同一幂等键。版本冲突时请刷新。</p><button className="primary-button" type="submit" disabled={saving || loading || history === null}>{saving ? "正在保存…" : "保存新版本"}</button></div>
        </form>
      </section>

      <section className="panel">
        <div className="panel-head"><div><p className="eyebrow">VERSION HISTORY</p><h3>规则变更历史</h3></div><span className="panel-count">{history?.history.length ?? 0} 个版本</span></div>
        {history ? (
          <div className="inventory-table-wrap"><table className="inventory-table rule-history-table"><thead><tr><th>版本</th><th>状态</th><th>触发阈值</th><th>操作人</th><th>更新时间</th><th>原因</th></tr></thead><tbody>
            {history.history.map((item) => <tr key={item.version}><td><strong>v{item.version}</strong></td><td><span className={`count-chip ${item.enabled ? "ok" : "danger"}`}>{item.enabled ? "启用" : "停用"}</span></td><td>{item.threshold}</td><td>{item.actor}</td><td>{formatDateTime(item.updated_at)}</td><td>{item.reason}</td></tr>)}
          </tbody></table></div>
        ) : null}
      </section>
    </main>
  );
}
