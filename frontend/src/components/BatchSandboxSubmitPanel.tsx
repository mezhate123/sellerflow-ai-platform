// 批量 sandbox 提交面板: 选择多份已批准定稿, 逐项显示状态并按小批次安全停止.
import { useEffect, useRef, useState } from "react";

import {
  ApiError,
  getErrorMessage,
  preflightExecutions,
  submitListingToPlatform,
} from "../api";
import {
  BATCH_EXECUTION_CHUNK_SIZE,
  buildWaitingBatchItems,
  classifyBatchExecutionResult,
  countBatchExecutionItems,
  createBatchExecutionKey,
  retryableBatchItems,
  type BatchExecutionItem,
  type BatchExecutionItemStatus,
} from "../batchExecution";
import {
  canReplayExistingExecution,
  parseExecutionPreflightResponse,
  preflightErrorMessage,
  preflightIssueSummary,
  splitPreflightTaskIds,
} from "../executionPreflight";
import type {
  ExecutionDetail,
  ListingTaskSummary,
  SafeExecutionPreflightItem,
} from "../types";

interface BatchSandboxSubmitPanelProps {
  /** 已批准且当前没有有效执行任务的草稿, 由执行中心统一过滤. */
  availableTasks: ListingTaskSummary[];
  /** 全量有效执行已核对完成前禁止发起或继续批量提交, 避免重复创建平台任务. */
  catalogReady?: boolean;
  /** 登录会话解析出的可信操作人显示值, 同一批提交期间保持不变. */
  operator: string;
  /** 后端成功返回一份执行结果时同步给执行中心列表. */
  onExecutionChanged: (execution: ExecutionDetail) => void;
  /** 批次结束后通知父级重新查询当前筛选页和全量执行任务. */
  onBatchCompleted?: () => Promise<void> | void;
  /** 通知父级批量运行状态, 用于禁用单份提交和刷新, 避免交叉重复操作. */
  onRunningChange: (running: boolean) => void;
}

const STATUS_LABELS: Record<BatchExecutionItemStatus, string> = {
  waiting: "等待",
  submitting: "提交中",
  success: "成功",
  failed: "失败",
};

/** 展示候选定稿、批次进度、停止入口和仅继续失败/未处理项的入口. */
export default function BatchSandboxSubmitPanel({
  availableTasks,
  catalogReady = true,
  operator,
  onExecutionChanged,
  onBatchCompleted,
  onRunningChange,
}: BatchSandboxSubmitPanelProps) {
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [items, setItems] = useState<BatchExecutionItem[]>([]);
  const [running, setRunning] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preflightNotice, setPreflightNotice] = useState<string | null>(null);
  const itemsRef = useRef<BatchExecutionItem[]>([]);
  const runningRef = useRef(false);
  const stopRequestedRef = useRef(false);

  // 有效执行或重新加载后, 自动移除不再可提交的勾选项, 防止成功草稿被再次选中.
  useEffect(() => {
    const available = new Set(availableTasks.map((task) => task.id));
    setSelectedIds((current) => {
      const next = new Set([...current].filter((taskId) => available.has(taskId)));
      return next.size === current.size ? current : next;
    });
  }, [availableTasks]);

  const counts = countBatchExecutionItems(items);
  const continuationItems = retryableBatchItems(items);
  const availableIds = new Set(availableTasks.map((task) => task.id));
  const selectedAvailableCount = [...selectedIds].filter((taskId) => availableIds.has(taskId)).length;
  const allSelected = availableTasks.length > 0 && selectedAvailableCount === availableTasks.length;

  /** 同步更新引用与 React 状态, 让并发小批次完成时不会基于陈旧快照覆盖其他项结果. */
  function updateItems(updater: (current: BatchExecutionItem[]) => BatchExecutionItem[]) {
    const next = updater(itemsRef.current);
    itemsRef.current = next;
    setItems(next);
  }

  /** 只修改指定草稿的结果, 其他并发项保持各自状态. */
  function patchItem(taskId: string, patch: Partial<BatchExecutionItem>) {
    updateItems((current) =>
      current.map((item) => (item.taskId === taskId ? { ...item, ...patch } : item)),
    );
  }

  /** 勾选或取消一份尚可提交的已批准定稿. */
  function toggleTask(taskId: string) {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (next.has(taskId)) next.delete(taskId);
      else next.add(taskId);
      return next;
    });
  }

  /** 全选或取消当前全部候选草稿; 运行期间界面会禁用该入口. */
  function toggleAll() {
    setSelectedIds(allSelected ? new Set() : new Set(availableTasks.map((task) => task.id)));
  }

  /** 执行一份提交并归并明确成功、明确失败、未知结果与网络未确认分支. */
  async function submitOne(item: BatchExecutionItem, actor: string): Promise<void> {
    // 调用前键已写入条目; 并发完成时只更新自己的 taskId, 不会覆盖其他成功项.
    const idempotencyKey = item.idempotencyKey;
    if (!idempotencyKey) {
      patchItem(item.taskId, {
        status: "failed",
        retryable: false,
        message: "缺少提交幂等键，未发送请求",
      });
      return;
    }
    try {
      const result = await submitListingToPlatform(item.taskId, idempotencyKey, actor);
      const classified = classifyBatchExecutionResult(result);
      patchItem(item.taskId, {
        status: classified.status,
        retryable: classified.retryable,
        idempotencyKey: classified.retainKey ? idempotencyKey : null,
        executionId: result.id,
        externalId: result.external_id,
        message: classified.message,
      });
      // 任何后端响应都已形成可读回执行记录, 即使失败或待对账也能在执行列表继续处理.
      onExecutionChanged(result);
      if (classified.status === "success") {
        setSelectedIds((current) => {
          const next = new Set(current);
          next.delete(item.taskId);
          return next;
        });
      }
    } catch (caught) {
      // 网络错误或 5xx 可能发生在平台落库之后, 必须保留原键供重试读回同一结果.
      const definiteClientRejection =
        caught instanceof ApiError && caught.status >= 400 && caught.status < 500;
      patchItem(item.taskId, {
        status: "failed",
        retryable: !definiteClientRejection,
        idempotencyKey: definiteClientRejection ? null : idempotencyKey,
        message: definiteClientRejection
          ? `请求被拒绝：${getErrorMessage(caught)}`
          : `请求结果未确认：${getErrorMessage(caught)}。继续时会复用原幂等键。`,
      });
    }
  }

  /** 按五份小批次并发提交; 单份失败不会拒绝 Promise.all, 其余项继续落定. */
  async function runItems(baseItems: BatchExecutionItem[], actor: string) {
    const prepared = baseItems.map((item) => ({
      ...item,
      status: "waiting" as const,
      executionId: null,
      externalId: null,
      message: item.idempotencyKey ? "等待复用原幂等键继续" : "等待提交",
      // 待继续项要么保留网络重试键, 要么为新的提交尝试生成独立键.
      idempotencyKey: item.idempotencyKey ?? createBatchExecutionKey(item.taskId),
    }));
    updateItems((current) =>
      current.map((currentItem) => prepared.find((item) => item.taskId === currentItem.taskId) ?? currentItem),
    );

    for (let offset = 0; offset < prepared.length; offset += BATCH_EXECUTION_CHUNK_SIZE) {
      if (stopRequestedRef.current) break;
      const chunk = prepared.slice(offset, offset + BATCH_EXECUTION_CHUNK_SIZE);
      updateItems((current) =>
        current.map((item) =>
          chunk.some((target) => target.taskId === item.taskId)
            ? { ...item, status: "submitting", message: "正在提交到 sandbox…" }
            : item,
        ),
      );
      await Promise.all(chunk.map((item) => submitOne(item, actor)));
    }
    if (stopRequestedRef.current) {
      updateItems((current) =>
        current.map((item) =>
          item.status === "waiting"
            ? { ...item, message: "已在当前小批次结束后停止，等待继续" }
            : item,
        ),
      );
    }
  }

  /** 统一管理运行锁与父级互斥状态, 防止并发启动或刷新导致重复提交. */
  async function runBatch(baseItems: BatchExecutionItem[], actor: string) {
    if (runningRef.current) return;
    runningRef.current = true;
    stopRequestedRef.current = false;
    setRunning(true);
    setStopping(false);
    setError(null);
    setPreflightNotice(null);
    onRunningChange(true);
    try {
      let eligibleItems: BatchExecutionItem[];
      try {
        // 所有不超过 50 项的分片均通过预检后, 才允许生成新键或发送正式提交.
        // 只缓存经协议清洗后的安全项, 避免未经校验的后端文案进入界面.
        const preflightItems = new Map<string, SafeExecutionPreflightItem>();
        for (const chunk of splitPreflightTaskIds(baseItems.map((item) => item.taskId))) {
          const rawPreflight = await preflightExecutions("sandbox", chunk);
          const parsed = parseExecutionPreflightResponse(
            rawPreflight,
            "sandbox",
            chunk,
          );
          for (const item of parsed.items) {
            preflightItems.set(item.listing_task_id, item);
          }
        }
        const decisions = baseItems.map((item) => {
          const result = preflightItems.get(item.taskId);
          if (!result) {
            throw new Error(preflightErrorMessage(new Error("missing preflight item")));
          }
          const replayable = canReplayExistingExecution(
            result,
            item.idempotencyKey !== null,
          );
          return {
            item,
            allowed: result.submittable || replayable,
            message: preflightIssueSummary(result),
          };
        });
        const blockedByTask = new Map(
          decisions
            .filter((decision) => !decision.allowed)
            .map((decision) => [decision.item.taskId, decision.message]),
        );
        eligibleItems = decisions
          .filter((decision) => decision.allowed)
          .map((decision) => decision.item);
        updateItems((current) =>
          current.map((currentItem) => {
            const blockedMessage = blockedByTask.get(currentItem.taskId);
            if (blockedMessage !== undefined) {
              return {
                ...currentItem,
                status: "failed",
                retryable: false,
                // 普通阻断不能继续占用旧键, 避免后续误把已失效尝试读回为新提交.
                idempotencyKey: null,
                message: `发布前预检阻断：${blockedMessage}`,
              };
            }
            if (eligibleItems.some((item) => item.taskId === currentItem.taskId)) {
              return {
                ...currentItem,
                status: "waiting",
                retryable: true,
                message: "发布前预检通过，等待提交",
              };
            }
            return currentItem;
          }),
        );
        setPreflightNotice(
          blockedByTask.size > 0
            ? `发布前预检完成：可提交 ${eligibleItems.length} 份，阻断 ${blockedByTask.size} 份。`
            : `发布前预检完成：可提交 ${eligibleItems.length} 份。`,
        );
      } catch (caught) {
        setError(preflightErrorMessage(caught));
        // 预检失败发生在正式提交和建键之前, 此时所有旧键仍保持原样.
        return;
      }
      if (stopRequestedRef.current) {
        updateItems((current) =>
          current.map((item) =>
            eligibleItems.some((target) => target.taskId === item.taskId)
              ? { ...item, message: "已在预检阶段停止，等待继续" }
              : item,
          ),
        );
        return;
      }
      await runItems(eligibleItems, actor);
    } finally {
      try {
        // 先等待父级刷新服务端事实, 刷新完成前继续保持运行互斥, 防止重复提交.
        await onBatchCompleted?.();
      } finally {
        runningRef.current = false;
        stopRequestedRef.current = false;
        setRunning(false);
        setStopping(false);
        onRunningChange(false);
      }
    }
  }

  /** 将已勾选且仍无有效执行的草稿作为新批次提交, 已成功项不会留在范围内. */
  async function startBatch() {
    const actor = operator.trim();
    if (!actor) {
      setError("请先填写当前操作人。");
      return;
    }
    const selectedTasks = availableTasks.filter((task) => selectedIds.has(task.id));
    if (selectedTasks.length === 0) {
      setError("请至少选择一份尚无有效执行任务的已批准定稿。");
      return;
    }
    const initial = buildWaitingBatchItems(selectedTasks);
    itemsRef.current = initial;
    setItems(initial);
    await runBatch(initial, actor);
  }

  /** 只继续明确失败、网络未确认或停止后尚未处理的草稿, 不包含成功和待对账项. */
  async function continuePending() {
    const actor = operator.trim();
    if (!actor) {
      setError("请先填写当前操作人。");
      return;
    }
    const targets = retryableBatchItems(itemsRef.current);
    if (targets.length === 0) return;
    await runBatch(targets, actor);
  }

  /** 只设置批次边界停止标记, 已发出的请求会正常完成并写回逐项结果. */
  function requestStop() {
    if (!runningRef.current) return;
    stopRequestedRef.current = true;
    setStopping(true);
  }

  return (
    <section className="batch-submit-panel" aria-labelledby="batch-submit-heading">
      <div className="panel-head">
        <div>
          <p className="eyebrow">BATCH SANDBOX SUBMIT</p>
          <h3 id="batch-submit-heading">批量提交已批准定稿到 sandbox</h3>
        </div>
        <span className="panel-count">每批最多 {BATCH_EXECUTION_CHUNK_SIZE} 份</span>
      </div>
      <p className="report-note">
        只列出已批准且尚无有效执行任务的定稿。每份草稿使用独立幂等键；网络未确认时继续操作会复用原键，已成功项不会再次提交。
      </p>

      {availableTasks.length > 0 ? (
        <>
          <div className="batch-submit-toolbar">
            <label>
              <input
                type="checkbox"
                checked={allSelected}
                onChange={toggleAll}
                disabled={running || !catalogReady}
                aria-label="全选可提交草稿"
              />
              <span>全选（已选 {selectedAvailableCount} / {availableTasks.length}）</span>
            </label>
            <small>待提交候选不含提交中、可售、暂停、处理中或待对账的执行任务；明确失败项可重新发起。</small>
          </div>
          <div className="batch-submit-candidates" aria-label="可批量提交的已批准定稿">
            {availableTasks.map((task) => (
              <label key={task.id} className="batch-submit-candidate">
                <input
                  type="checkbox"
                  checked={selectedIds.has(task.id)}
                  onChange={() => toggleTask(task.id)}
                  disabled={running || !catalogReady}
                  aria-label={`选择 ${task.sku}`}
                />
                <span><strong>{task.sku}</strong><small>{task.product_name}</small></span>
              </label>
            ))}
          </div>
        </>
      ) : (
        <div className="check-ok">当前没有可批量提交的已批准定稿</div>
      )}

      <div className="batch-submit-actions">
        <button
          className="primary-button"
          type="button"
          onClick={() => void startBatch()}
          disabled={running || !catalogReady || selectedAvailableCount === 0 || !operator.trim()}
        >
          {running
            ? "正在批量提交…"
            : !catalogReady
              ? "正在核对已有执行任务…"
              : `批量提交到模拟平台（${selectedAvailableCount}）`}
        </button>
        {running ? (
          <button className="return-button" type="button" onClick={requestStop} disabled={stopping}>
            {stopping ? "将在当前批次完成后停止…" : "停止后续批次"}
          </button>
        ) : null}
        {!running && continuationItems.length > 0 ? (
          <button className="secondary-button" type="button" onClick={() => void continuePending()} disabled={!catalogReady || !operator.trim()}>
            重试/继续未完成 {continuationItems.length} 份
          </button>
        ) : null}
      </div>

      {error ? <div className="action-error" role="alert">{error}</div> : null}
      {preflightNotice ? <div className="batch-preflight-notice" role="status">{preflightNotice}</div> : null}
      {items.length > 0 ? (
        <div className="batch-submit-results" aria-live="polite">
          <div className="batch-submit-progress" role="status">
            <strong>
              已确认成功 {counts.success} · 失败 {counts.failed} · 等待 {counts.waiting} · 提交中 {counts.submitting}
            </strong>
            <progress value={counts.settled} max={counts.total} />
          </div>
          <div className="batch-submit-result-list">
            {items.map((item) => (
              <article key={item.taskId} className={`batch-submit-result status-${item.status}`}>
                <div>
                  <strong>{item.sku}</strong>
                  <span>{item.productName}</span>
                </div>
                <span className={`batch-submit-status status-${item.status}`}>{STATUS_LABELS[item.status]}</span>
                <p>{item.message}</p>
                {item.externalId ? <small>外部编号：{item.externalId}</small> : null}
                {item.idempotencyKey ? <code>幂等键：{item.idempotencyKey}</code> : null}
                {item.status === "failed" && !item.retryable ? <small>该项不会进入自动继续列表，请按提示人工处理。</small> : null}
              </article>
            ))}
          </div>
        </div>
      ) : null}
    </section>
  );
}
