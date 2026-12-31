// 多轮修订面板: 汇总不可变版本、每轮审核事件, 并支持任意两个版本按字段对照.
import { useEffect, useState } from "react";

import { getListingVersion, listListingVersions } from "../api";
import { draftFieldLabel, eventLabel, formatDateTime } from "../format";
import type {
  ListingDraft,
  ListingVersionDetail,
  ListingVersionHistoryResponse,
  ListingVersionSummary,
  TaskStatus,
} from "../types";

interface VersionHistoryPanelProps {
  /** 当前审核任务编号. */
  taskId: string;
  /** 详情当前版本, 用作新加载时的默认对照目标. */
  currentVersion: number;
  /** 版本号与事件数组合令牌, 保存或审核后触发重新读取. */
  refreshToken: string;
  /** 只有待审核任务允许把历史版本恢复为新草稿. */
  taskStatus: TaskStatus;
  /** 提交恢复操作; 成功后组件清空表单, 失败时保留输入和原因. */
  onRestoreVersion: (version: number, reason: string) => Promise<boolean>;
}

type DraftComparableField = "title" | "key_points" | "description" | "search_terms" | "attributes";

/** 获取一个版本中用于业务对照的五个页面字段. */
function comparableFields(draft: ListingDraft): Record<DraftComparableField, string> {
  return {
    title: draft.title.text,
    key_points: draft.key_points.map((point) => point.text).join("\n"),
    description: draft.description.text,
    search_terms: draft.search_terms.join("\n"),
    attributes: draft.attributes.map((attribute) => `${attribute.name}: ${attribute.value}`).join("\n"),
  };
}

/** 把标题、数组和属性渲染为适合并排阅读的文本块. */
function DraftFieldValue({ field, value }: { field: DraftComparableField; value: string }) {
  const lines = value ? value.split("\n") : ["（空）"];
  if (field === "title" || field === "description") {
    return <p>{value || "（空）"}</p>;
  }
  if (field === "attributes") {
    return <ul>{lines.map((line, index) => <li key={`${line}-${index}`}>{line}</li>)}</ul>;
  }
  if (field === "key_points") {
    return <ol>{lines.map((line, index) => <li key={`${line}-${index}`}>{line}</li>)}</ol>;
  }
  return <div className="version-term-list">{lines.map((line, index) => <span key={`${line}-${index}`}>{line}</span>)}</div>;
}

/** 展示一个版本的作者、关联事件和历史定位信息. */
function VersionTimelineCard({
  item,
  isBase,
  isTarget,
  canRestore,
  currentVersion,
  onTarget,
  onRestore,
}: {
  item: ListingVersionSummary;
  isBase: boolean;
  isTarget: boolean;
  canRestore: boolean;
  currentVersion: number;
  onTarget: (version: number) => void;
  onRestore: (version: number) => void;
}) {
  return (
    <article className={`version-card${isTarget ? " selected" : ""}`}>
      <div className="version-card-head">
        <div>
          <strong>v{item.version} · {item.author_type === "ai" ? "AI 原稿" : "人工修订"}</strong>
          <span>{item.author_name} · {formatDateTime(item.created_at)}</span>
        </div>
        <div className="version-card-actions">
          {isBase ? <span className="version-role">对照基准</span> : null}
          <button className="text-button" type="button" onClick={() => onTarget(item.version)} disabled={isTarget}>
            {isTarget ? "当前目标" : "设为对照目标"}
          </button>
          {canRestore && item.version !== currentVersion ? (
            <button className="text-button restore-version-button" type="button" onClick={() => onRestore(item.version)}>
              恢复为新稿
            </button>
          ) : null}
        </div>
      </div>
      <div className="version-event-list">
        {item.events.map((event) => (
          <div key={event.id} className={`version-event event-${event.event_type}`}>
            <span><strong>{event.restored_from_version ? `从 v${event.restored_from_version} 恢复` : eventLabel(event.event_type)}</strong> · {event.actor} · {formatDateTime(event.occurred_at)}</span>
            {event.changed_fields.length > 0 ? <small>修改字段：{event.changed_fields.map(draftFieldLabel).join("、")}</small> : null}
            {event.comment ? <small>{event.comment}</small> : null}
          </div>
        ))}
      </div>
    </article>
  );
}

/** 加载版本时间线并默认对照 AI 原稿与当前版本, 支持选择任意基准和目标. */
export default function VersionHistoryPanel({ taskId, currentVersion, refreshToken, taskStatus, onRestoreVersion }: VersionHistoryPanelProps) {
  const [history, setHistory] = useState<ListingVersionHistoryResponse | null>(null);
  const [baseVersion, setBaseVersion] = useState(1);
  const [targetVersion, setTargetVersion] = useState(currentVersion);
  const [baseDetail, setBaseDetail] = useState<ListingVersionDetail | null>(null);
  const [targetDetail, setTargetDetail] = useState<ListingVersionDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [restoreVersion, setRestoreVersion] = useState<number | null>(null);
  const [restoreReason, setRestoreReason] = useState("");
  const [restoreBusy, setRestoreBusy] = useState(false);
  const [restoreError, setRestoreError] = useState<string | null>(null);

  /** 确认后把所选版本传给父级 API, 成功时关闭表单并依赖刷新令牌重载时间线. */
  async function confirmRestore() {
    if (restoreVersion === null || restoreReason.trim().length < 2 || restoreBusy) {
      return;
    }
    setRestoreBusy(true);
    setRestoreError(null);
    const succeeded = await onRestoreVersion(restoreVersion, restoreReason.trim());
    setRestoreBusy(false);
    if (succeeded) {
      setRestoreVersion(null);
      setRestoreReason("");
    } else {
      setRestoreError("恢复失败，请查看页面上方的错误信息后重试或取消。");
    }
  }

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    void listListingVersions(taskId)
      .then((result) => {
        if (cancelled) {
          return;
        }
        setHistory(result);
        setBaseVersion((current) => result.versions.some((item) => item.version === current) ? current : result.versions[0]?.version ?? 1);
        setTargetVersion(result.current_version);
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setError(caught instanceof Error ? caught.message : "无法读取修订版本");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => { cancelled = true; };
  }, [taskId, refreshToken]);

  useEffect(() => {
    if (history === null || baseVersion < 1 || targetVersion < 1) {
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    void Promise.all([getListingVersion(taskId, baseVersion), getListingVersion(taskId, targetVersion)])
      .then(([base, target]) => {
        if (!cancelled) {
          setBaseDetail(base);
          setTargetDetail(target);
        }
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setError(caught instanceof Error ? caught.message : "无法读取所选版本");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => { cancelled = true; };
  }, [baseVersion, history, targetVersion, taskId]);

  if (loading && history === null) {
    return <section className="history-panel version-panel" aria-label="修订版本时间线"><div className="queue-placeholder">正在读取不可变版本…</div></section>;
  }
  if (error && history === null) {
    return <section className="history-panel version-panel" aria-label="修订版本时间线"><div className="inline-error"><p>{error}</p></div></section>;
  }

  const fields = baseDetail && targetDetail ? comparableFields(baseDetail.draft) : null;
  const targetFields = targetDetail ? comparableFields(targetDetail.draft) : null;
  const changed = fields && targetFields
    ? (Object.keys(fields) as DraftComparableField[]).filter((field) => fields[field] !== targetFields[field])
    : [];

  return (
    <section className="history-panel version-panel" aria-labelledby="version-history-heading">
      <div className="panel-head">
        <div>
          <p className="eyebrow">REVISION TIMELINE</p>
          <h3 id="version-history-heading">版本时间线与修订对照</h3>
        </div>
        <span className="panel-count">{history?.versions.length ?? 0} 个不可变版本</span>
      </div>

      <div className="version-timeline">
        {history?.versions.map((item) => (
          <VersionTimelineCard
            key={item.version}
            item={item}
            isBase={item.version === baseVersion}
            isTarget={item.version === targetVersion}
            canRestore={taskStatus === "needs_review" && !restoreBusy}
            currentVersion={currentVersion}
            onTarget={setTargetVersion}
            onRestore={(version) => {
              setRestoreVersion(version);
              setRestoreReason("");
              setRestoreError(null);
            }}
          />
        ))}
      </div>

      {restoreVersion !== null ? (
        <div className="restore-version-form" role="group" aria-label="恢复历史版本">
          <div>
            <strong>把 v{restoreVersion} 恢复为新草稿</strong>
            <small>将追加为 v{currentVersion + 1} 并重新运行当前检查；旧版本和当前历史不会被覆盖。</small>
          </div>
          <label>
            <span>恢复原因（至少 2 个字符）</span>
            <textarea
              value={restoreReason}
              onChange={(event) => setRestoreReason(event.target.value)}
              disabled={restoreBusy}
              maxLength={2000}
              rows={2}
              placeholder="例如：后续改写出现偏差，恢复上一轮文案后重新审核。"
            />
          </label>
          {restoreError ? <div className="action-error" role="alert">{restoreError}</div> : null}
          <div className="restore-version-actions">
            <button className="ghost-button" type="button" onClick={() => setRestoreVersion(null)} disabled={restoreBusy}>取消</button>
            <button className="primary-button" type="button" onClick={() => void confirmRestore()} disabled={restoreBusy || restoreReason.trim().length < 2}>
              {restoreBusy ? "正在恢复…" : "确认恢复为新稿"}
            </button>
          </div>
        </div>
      ) : null}

      <div className="version-compare-toolbar">
        <label>
          <span>对照基准</span>
          <select value={baseVersion} onChange={(event) => setBaseVersion(Number(event.target.value))}>
            {history?.versions.map((item) => <option key={item.version} value={item.version}>v{item.version} · {item.author_name}</option>)}
          </select>
        </label>
        <span className="compare-arrow" aria-hidden="true">→</span>
        <label>
          <span>对照目标</span>
          <select value={targetVersion} onChange={(event) => setTargetVersion(Number(event.target.value))}>
            {history?.versions.map((item) => <option key={item.version} value={item.version}>v{item.version} · {item.author_name}</option>)}
          </select>
        </label>
        <strong className="compare-summary">{loading ? "正在读取…" : changed.length === 0 ? "页面字段没有变化" : `共 ${changed.length} 个页面字段变化`}</strong>
      </div>

      {error ? <div className="inline-error"><p>{error}</p></div> : null}
      {fields && targetFields && baseDetail && targetDetail ? (
        <div className="version-comparison">
          {(Object.keys(fields) as DraftComparableField[]).map((field) => {
            const isChanged = fields[field] !== targetFields[field];
            return (
              <article className={isChanged ? "version-diff-row changed" : "version-diff-row"} key={field} data-field={field}>
                <div className="version-diff-head">
                  <strong>{draftFieldLabel(field)}</strong>
                  <span>{isChanged ? "已修改" : "未修改"}</span>
                </div>
                <div className="version-diff-columns">
                  <div><small>v{baseDetail.version} 基准</small><DraftFieldValue field={field} value={fields[field]} /></div>
                  <div><small>v{targetDetail.version} 目标</small><DraftFieldValue field={field} value={targetFields[field]} /></div>
                </div>
              </article>
            );
          })}
          <article className={baseDetail.review.missing_fields.join(",") !== targetDetail.review.missing_fields.join(",") || baseDetail.review.risk_findings.length !== targetDetail.review.risk_findings.length ? "version-diff-row changed" : "version-diff-row"}>
            <div className="version-diff-head"><strong>检查报告</strong><span>缺失字段与风险数量</span></div>
            <div className="version-diff-columns">
              <div><small>v{baseDetail.version}</small><p>缺失 {baseDetail.review.missing_fields.length} 项 · 风险 {baseDetail.review.risk_findings.length} 条</p></div>
              <div><small>v{targetDetail.version}</small><p>缺失 {targetDetail.review.missing_fields.length} 项 · 风险 {targetDetail.review.risk_findings.length} 条</p></div>
            </div>
          </article>
        </div>
      ) : null}
    </section>
  );
}
