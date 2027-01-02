// 平台执行中心: 服务端筛选分页、平台提交、异常定位、对账与全量重复提交保护.
import { useEffect, useRef, useState } from "react";

import {
  batchUpdateInventory,
  getErrorMessage,
  listExecutions,
  listExecutionPlatforms,
  listListingTasks,
  pauseExecution,
  preflightExecutions,
  reconcileExecution,
  resumeExecution,
  retryExecution,
  submitListingToPlatform,
  updateExecutionInventory,
} from "../api";
import { availableExecutionTasks } from "../batchExecution";
import {
  canReplayExistingExecution,
  parseExecutionPreflightResponse,
  preflightErrorMessage,
  preflightIssueSummary,
} from "../executionPreflight";
import {
  executionActionLabel,
  executionActionStatusLabel,
  executionEventLabel,
  executionStatusLabel,
  formatDateTime,
  isPausedByInventory,
  parseInventoryBatch,
} from "../format";
import type {
  ExecutionDetail,
  ExecutionPlatform,
  ExecutionPlatformCapability,
  ExecutionStatus,
  InventoryBatchResult,
  ListingTaskSummary,
  SafeExecutionPreflightItem,
} from "../types";
import BatchSandboxSubmitPanel from "./BatchSandboxSubmitPanel";

interface ExecutionCenterProps {
  /** 当前操作人, 与审核工作台共享, 用于后端审计. */
  operator: string;
  /** 修改当前操作人. */
  onOperatorChange: (value: string) => void;
}

/** 生成带业务前缀的幂等键; 网络失败时沿用同一个键, 避免用户重试产生重复平台动作. */
function createIdempotencyKey(prefix: string): string {
  const random =
    typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `${prefix}-${random}`;
}

const UNCERTAIN: ExecutionStatus[] = ["submitting", "pausing", "resuming", "reconciling"];
const RETRY_ACTION_LABELS = {
  submit_listing: "提交",
  pause_listing: "暂停",
  resume_listing: "恢复",
} as const;
const PLATFORM_LABELS: Record<ExecutionPlatform, string> = {
  sandbox: "模拟平台",
  shopify: "Shopify 开发测试店",
};
const PLATFORM_BANNERS: Record<ExecutionPlatform, string> = {
  sandbox: "SANDBOX · 模拟平台",
  shopify: "SHOPIFY · 开发测试店",
};
const PLATFORM_SHORT_LABELS: Record<ExecutionPlatform, string> = {
  sandbox: "SANDBOX",
  shopify: "SHOPIFY",
};
const EXECUTION_STATUSES: ExecutionStatus[] = [
  "active",
  "paused",
  "failed",
  "reconciling",
  "submitting",
  "pausing",
  "resuming",
];
const QUICK_FILTERS: Array<{ status: ExecutionStatus; label: string }> = [
  { status: "failed", label: "失败" },
  { status: "reconciling", label: "待对账" },
  { status: "paused", label: "已暂停" },
  { status: "active", label: "可售" },
];
const PAGE_SIZE = 20;
const ALL_EXECUTION_PAGE_SIZE = 100;
// 全量核对用于防重复提交; 设置页数上限, 超限时保持提交锁定而不是误判为已核对完成.
const MAX_ALL_EXECUTION_PAGES = 1000;

interface ExecutionQueryFilters {
  platform?: ExecutionPlatform;
  status?: ExecutionStatus;
}

/** 判断执行记录是否命中当前平台与状态筛选. */
function matchesExecutionFilters(item: ExecutionDetail, filters: ExecutionQueryFilters): boolean {
  return (
    (filters.platform === undefined || item.platform === filters.platform)
    && (filters.status === undefined || item.status === filters.status)
  );
}

/** 把刚返回的执行记录合并进当前筛选页, 供操作后即时反馈和刷新结果校正. */
function reconcileExecutionPage(
  page: { items: ExecutionDetail[]; total: number },
  results: ExecutionDetail[],
  filters: ExecutionQueryFilters,
): { items: ExecutionDetail[]; total: number } {
  const items = [...page.items];
  let total = page.total;
  const uniqueResults = new Map(results.map((item) => [item.id, item]));
  for (const result of uniqueResults.values()) {
    const index = items.findIndex((item) => item.id === result.id);
    const matches = matchesExecutionFilters(result, filters);
    if (matches) {
      if (index >= 0) {
        items[index] = result;
      } else {
        items.unshift(result);
        total += 1;
      }
    } else if (index >= 0) {
      items.splice(index, 1);
      total = Math.max(0, total - 1);
    }
  }
  return { items: items.slice(0, PAGE_SIZE), total };
}

/** 合并全量执行记录; 新结果放在最前, 已存在记录用最新服务端状态覆盖. */
function mergeExecutionCatalog(
  current: ExecutionDetail[],
  results: ExecutionDetail[],
): ExecutionDetail[] {
  const updates = new Map(results.map((item) => [item.id, item]));
  return [
    ...updates.values(),
    ...current.filter((item) => !updates.has(item.id)),
  ];
}

/** 判断服务端记录是否已经追上本地操作响应; 时间相同且内容一致也视为已追上. */
function serverRecordCaughtUp(server: ExecutionDetail, pending: ExecutionDetail): boolean {
  const serverTime = Date.parse(server.updated_at);
  const pendingTime = Date.parse(pending.updated_at);
  if (serverTime > pendingTime) return true;
  if (serverTime < pendingTime) return false;
  return JSON.stringify(server) === JSON.stringify(pending);
}

/** 循环读取全部平台、全部状态执行记录; 检测空页、总数、重复项和无进展以避免遗留 Mock 死循环. */
async function loadAllExecutionRecords(): Promise<{
  items: ExecutionDetail[];
  complete: boolean;
}> {
  const collected: ExecutionDetail[] = [];
  const seen = new Set<string>();
  let offset = 0;
  let observedTotal = 0;
  for (let pageCount = 0; pageCount < MAX_ALL_EXECUTION_PAGES; pageCount += 1) {
    const page = await listExecutions({ limit: ALL_EXECUTION_PAGE_SIZE, offset });
    observedTotal = Math.max(observedTotal, page.total);
    let added = 0;
    for (const item of page.items) {
      if (!seen.has(item.id)) {
        seen.add(item.id);
        collected.push(item);
        added += 1;
      }
    }
    if (page.items.length === 0) {
      return { items: collected, complete: collected.length >= observedTotal };
    }
    if (added === 0) {
      return { items: collected, complete: collected.length >= observedTotal };
    }
    if (collected.length >= observedTotal) {
      return { items: collected, complete: true };
    }
    const nextOffset = offset + page.items.length;
    if (nextOffset <= offset) {
      return { items: collected, complete: false };
    }
    offset = nextOffset;
  }
  return { items: collected, complete: false };
}

export default function ExecutionCenter({ operator, onOperatorChange }: ExecutionCenterProps) {
  const [executions, setExecutions] = useState<ExecutionDetail[]>([]);
  const executionsRef = useRef<ExecutionDetail[]>([]);
  const [allExecutions, setAllExecutions] = useState<ExecutionDetail[]>([]);
  const allExecutionsRef = useRef<ExecutionDetail[]>([]);
  const [total, setTotal] = useState(0);
  const totalRef = useRef(0);
  const [pageOffset, setPageOffset] = useState(0);
  const pageOffsetRef = useRef(0);
  const [platformFilter, setPlatformFilter] = useState<ExecutionPlatform | "">("");
  const platformFilterRef = useRef<ExecutionPlatform | "">("");
  const [statusFilter, setStatusFilter] = useState<ExecutionStatus | "">("");
  const statusFilterRef = useRef<ExecutionStatus | "">("");
  const [approvedTasks, setApprovedTasks] = useState<ListingTaskSummary[]>([]);
  const [platformCapabilities, setPlatformCapabilities] = useState<ExecutionPlatformCapability[]>([]);
  const [selectedPlatform, setSelectedPlatform] = useState<ExecutionPlatform>("sandbox");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedTaskId, setSelectedTaskId] = useState("");
  const [inventoryInput, setInventoryInput] = useState("0");
  const [batchText, setBatchText] = useState("");
  const [batchResults, setBatchResults] = useState<InventoryBatchResult[]>([]);
  const [retryReason, setRetryReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [catalogReady, setCatalogReady] = useState(false);
  const [pageLoaded, setPageLoaded] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [batchRunning, setBatchRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [preflightResult, setPreflightResult] = useState<{
    platform: ExecutionPlatform;
    taskId: string;
    item: SafeExecutionPreflightItem;
  } | null>(null);
  // 幂等键只在成功收到后端响应后移除; 超时重试继续使用同一键.
  const pendingKeys = useRef<Record<string, string>>({});
  // 操作响应先立即合并到界面; 随后的服务端刷新继续叠加这些最新结果, 防止旧 Mock 或慢响应回滚.
  const pendingResults = useRef<Map<string, ExecutionDetail>>(new Map());
  const pageRequestId = useRef(0);
  const catalogRequestId = useRef(0);
  const preflightRequestId = useRef(0);
  const previousSelectedId = useRef<string | null>(null);

  const selected = executions.find((item) => item.id === selectedId) ?? null;
  const hasActiveFilters = platformFilter !== "" || statusFilter !== "";
  const pageCount = total === 0 ? 0 : Math.ceil(total / PAGE_SIZE);
  const currentPage = total === 0 ? 0 : Math.floor(pageOffset / PAGE_SIZE) + 1;
  const selectedPlatformAvailable = platformCapabilities.some(
    (item) => item.platform === selectedPlatform && item.available,
  );
  const shopifyAvailable = platformCapabilities.some(
    (item) => item.platform === "shopify" && item.available,
  );
  const retryableAction = selected?.retryable_action ?? null;
  const retryableLabel = retryableAction === "pause_listing" || retryableAction === "resume_listing" || retryableAction === "submit_listing"
    ? RETRY_ACTION_LABELS[retryableAction]
    : null;

  /** 读取当前筛选条件, 空筛选不传给后端. */
  function currentFilters(): ExecutionQueryFilters {
    return {
      ...(platformFilterRef.current ? { platform: platformFilterRef.current } : {}),
      ...(statusFilterRef.current ? { status: statusFilterRef.current } : {}),
    };
  }

  /** 同步更新当前页状态与引用, 便于并发操作和刷新共用同一份最新事实. */
  function commitPage(items: ExecutionDetail[], nextTotal: number) {
    executionsRef.current = items;
    totalRef.current = nextTotal;
    setExecutions(items);
    setTotal(nextTotal);
  }

  /** 同步更新全量执行记录, 草稿去重判断只依赖该集合. */
  function commitAllExecutions(items: ExecutionDetail[]) {
    allExecutionsRef.current = items;
    setAllExecutions(items);
  }

  /** 立即合并一条操作响应, 让当前页与全量防重复判断不等待刷新即可见效. */
  function rememberExecutionResult(result: ExecutionDetail) {
    pendingResults.current.set(result.id, result);
    const reconciled = reconcileExecutionPage(
      { items: executionsRef.current, total: totalRef.current },
      [result],
      currentFilters(),
    );
    commitPage(reconciled.items, reconciled.total);
    commitAllExecutions(mergeExecutionCatalog(allExecutionsRef.current, [result]));
  }

  /**
   * 用服务端响应确认哪些本地操作结果已被追上.
   * 只有服务端记录更新时间不旧于本地结果时才移除待合并项, 避免较早发出的慢响应回滚状态.
   */
  function collectPendingOverrides(serverItems: ExecutionDetail[]): ExecutionDetail[] {
    const pending = pendingResults.current;
    if (pending.size === 0) return [];
    for (const serverItem of serverItems) {
      const local = pending.get(serverItem.id);
      if (local && serverRecordCaughtUp(serverItem, local)) {
        pending.delete(serverItem.id);
      }
    }
    return [...pending.values()];
  }

  /** 按服务端筛选与分页读取当前页; 页码越界时自动回退到最后一个有效页. */
  async function loadPage() {
    const requestId = ++pageRequestId.current;
    const filters = currentFilters();
    let offset = pageOffsetRef.current;
    setLoading(true);
    setError(null);
    try {
      let executionPage = await listExecutions({ limit: PAGE_SIZE, offset, ...filters });
      if (requestId !== pageRequestId.current) return;
      if (offset >= executionPage.total && executionPage.total > 0) {
        offset = Math.floor((executionPage.total - 1) / PAGE_SIZE) * PAGE_SIZE;
        executionPage = await listExecutions({ limit: PAGE_SIZE, offset, ...filters });
        if (requestId !== pageRequestId.current) return;
        pageOffsetRef.current = offset;
        setPageOffset(offset);
      }
      const reconciled = reconcileExecutionPage(
        { items: executionPage.items, total: executionPage.total },
        collectPendingOverrides(executionPage.items),
        filters,
      );
      commitPage(reconciled.items, reconciled.total);
      setPageLoaded(true);
      setSelectedId((current) =>
        current && reconciled.items.some((item) => item.id === current)
          ? current
          : (reconciled.items[0]?.id ?? null),
      );
    } catch (caught) {
      if (requestId === pageRequestId.current) {
        setError(getErrorMessage(caught));
      }
    } finally {
      if (requestId === pageRequestId.current) {
        setLoading(false);
      }
    }
  }

  /** 重新读取全部平台、全部状态执行记录以及批准草稿和平台能力; 未完整核对前保持提交锁定. */
  async function loadCatalog() {
    const requestId = ++catalogRequestId.current;
    setCatalogReady(false);
    setCatalogLoading(true);
    setError(null);
    try {
      const [fullExecutions, approvedPage, platformPage] = await Promise.all([
        loadAllExecutionRecords(),
        listListingTasks("approved"),
        listExecutionPlatforms(),
      ]);
      if (requestId !== catalogRequestId.current) return;
      const pendingOverrides = collectPendingOverrides(fullExecutions.items);
      commitAllExecutions(
        mergeExecutionCatalog(fullExecutions.items, pendingOverrides),
      );
      setApprovedTasks(approvedPage.items);
      setPlatformCapabilities(platformPage.items);
      // 服务端能力变化时退回始终可用的 sandbox, 不保留已不可选的 Shopify 状态.
      setSelectedPlatform((current) =>
        platformPage.items.some((item) => item.platform === current && item.available)
          ? current
          : "sandbox",
      );
      setSelectedTaskId((current) =>
        current || (approvedPage.items[0]?.id ?? ""),
      );
      setCatalogReady(fullExecutions.complete);
    } catch (caught) {
      if (requestId === catalogRequestId.current) {
        setError(getErrorMessage(caught));
      }
    } finally {
      if (requestId === catalogRequestId.current) {
        setCatalogLoading(false);
      }
    }
  }

  /** 同时刷新当前筛选页与全量执行记录, 用于初始加载、手动刷新和操作后收口. */
  async function reloadAll() {
    await Promise.all([loadPage(), loadCatalog()]);
  }

  useEffect(() => {
    void reloadAll();
  }, []);

  // 平台或任务变化后清除旧预检结论, 并让尚未返回的旧响应失效.
  useEffect(() => {
    preflightRequestId.current += 1;
    setPreflightResult(null);
  }, [selectedPlatform, selectedTaskId]);

  // 选中不同执行任务时显示它最近一次库存; 尚未上报过则默认输入 0 方便演练缺货规则.
  useEffect(() => {
    const current = executions.find((item) => item.id === selectedId);
    if (current) {
      setInventoryInput(String(current.inventory_quantity ?? 0));
    }
  }, [selectedId, executions]);

  // 仅在实际切换任务时清空重试理由; 首次自动选中是加载结果, 清空会与用户输入产生竞态.
  useEffect(() => {
    const previousId = previousSelectedId.current;
    previousSelectedId.current = selectedId;
    if (previousId !== null && previousId !== selectedId) {
      setRetryReason("");
    }
  }, [selectedId]);

  /** 用全量执行记录排除已有有效平台任务的草稿, 分页或筛选不能改变重复提交判断. */
  const availableTasks = availableExecutionTasks(approvedTasks, allExecutions);

  // 单份提交或批量成功产生有效执行后, 自动把下拉选项移到下一份仍可提交的草稿.
  useEffect(() => {
    setSelectedTaskId((current) =>
      availableTasks.some((task) => task.id === current) ? current : (availableTasks[0]?.id ?? ""),
    );
  }, [approvedTasks, allExecutions]);

  /** 获取或创建某个操作的稳定幂等键. */
  function keyFor(operation: string, prefix: string): string {
    const existing = pendingKeys.current[operation];
    if (existing) {
      return existing;
    }
    const created = createIdempotencyKey(prefix);
    pendingKeys.current[operation] = created;
    return created;
  }

  /** 切换单份提交目标平台, 清除上一平台的提示; 幂等键按平台隔离. */
  function selectPlatform(platform: ExecutionPlatform) {
    setSelectedPlatform(platform);
    setError(null);
    setNotice(null);
  }

  /** 变化筛选条件时回到第一页并清除旧详情选择, 再向服务端查询. */
  function changeFilters(nextPlatform: ExecutionPlatform | "", nextStatus: ExecutionStatus | "") {
    platformFilterRef.current = nextPlatform;
    statusFilterRef.current = nextStatus;
    pageOffsetRef.current = 0;
    setPlatformFilter(nextPlatform);
    setStatusFilter(nextStatus);
    setPageOffset(0);
    setSelectedId(null);
    void loadPage();
  }

  /** 跳转到上一页或下一页; 页码越界由服务端刷新逻辑兜底回退. */
  function goToPage(nextOffset: number) {
    if (nextOffset < 0) return;
    pageOffsetRef.current = nextOffset;
    setPageOffset(nextOffset);
    setSelectedId(null);
    void loadPage();
  }

  /** 将选中已批准草稿提交到当前选择的平台. */
  async function handleSubmit() {
    if (!selectedTaskId || !operator.trim() || batchRunning) {
      setError("请选择已批准草稿并填写当前操作人。");
      return;
    }
    if (!catalogReady) {
      setError("正在核对全部已有执行任务，请稍后再提交，避免重复创建平台任务。");
      return;
    }
    if (!selectedPlatformAvailable) {
      setError("当前进程未启用所选平台连接器，请切换平台或使用显式开发入口启动。");
      return;
    }
    setBusy("submit");
    setError(null);
    setNotice(null);
    const platform = selectedPlatform;
    const taskId = selectedTaskId;
    // 操作键包含平台与任务, 切换平台后不会误复用另一平台的幂等键.
    const operation = `submit:${platform}:${taskId}`;
    const requestId = ++preflightRequestId.current;
    let formalSubmissionStarted = false;
    try {
      const rawPreflight = await preflightExecutions(platform, [taskId]);
      if (requestId !== preflightRequestId.current) return;
      const preflight = parseExecutionPreflightResponse(
        rawPreflight,
        platform,
        [taskId],
      );
      const preflightItem = preflight.items[0]!;
      setPreflightResult({ platform, taskId, item: preflightItem });
      const existingKey = pendingKeys.current[operation];
      const canReplay = canReplayExistingExecution(preflightItem, existingKey !== undefined);
      if (!preflightItem.submittable && !canReplay) {
        // 阻断时保留零写入边界: 不生成新幂等键, 也不调用正式提交接口.
        return;
      }

      formalSubmissionStarted = true;
      const result = await submitListingToPlatform(
        taskId,
        existingKey ?? keyFor(operation, "submit"),
        operator.trim(),
        platform,
      );
      delete pendingKeys.current[operation];
      rememberExecutionResult(result);
      if (matchesExecutionFilters(result, currentFilters())) {
        setSelectedId(result.id);
      }
      await reloadAll();
      setNotice(
        result.status === "active"
          ? `${PLATFORM_LABELS[result.platform]}已确认上架，外部编号 ${result.external_id ?? "-"}。`
          : `平台结果状态为 ${executionStatusLabel(result.status)}，请按页面提示继续处理。`,
      );
    } catch (caught) {
      if (requestId !== preflightRequestId.current) return;
      setError(
        formalSubmissionStarted
          ? `${getErrorMessage(caught)} 可以直接重试，本次操作会复用同一个幂等键。`
          : preflightErrorMessage(caught),
      );
    } finally {
      setBusy(null);
    }
  }

  /** 执行暂停、恢复或对账动作并更新当前详情. */
  async function handleAction(action: "pause" | "resume" | "reconcile") {
    if (!selected || !operator.trim()) {
      setError("请选择执行任务并填写当前操作人。");
      return;
    }
    setBusy(action);
    setError(null);
    setNotice(null);
    const operation = `${action}:${selected.id}`;
    try {
      const key = keyFor(operation, action);
      const result =
        action === "pause"
          ? await pauseExecution(selected.id, key, operator.trim())
          : action === "resume"
            ? await resumeExecution(selected.id, key, operator.trim())
            : await reconcileExecution(selected.id, key, operator.trim());
      delete pendingKeys.current[operation];
      rememberExecutionResult(result);
      await reloadAll();
      const latestAction = result.actions.at(-1);
      if (latestAction?.status === "failed") {
        setError(`平台明确拒绝：${latestAction.error ?? result.last_error ?? "未提供原因"}。请确认条件后用“重试失败动作”再次提交。`);
      } else {
        setNotice(`平台状态已更新为：${executionStatusLabel(result.status)}。`);
      }
    } catch (caught) {
      setError(`${getErrorMessage(caught)} 可重试，本次操作会复用同一个幂等键。`);
    } finally {
      setBusy(null);
    }
  }

  /** 重试服务端认定的明确失败动作; 网络失败时复用幂等键, 平台再次明确拒绝则保留理由. */
  async function handleRetry() {
    const reason = retryReason.trim();
    if (!selected || !retryableAction || retryableLabel === null || !operator.trim()) {
      setError("当前没有可重试动作，或尚未填写操作人。");
      return;
    }
    if (reason.length < 2) {
      setError("重试前必须填写至少 2 个字符的原因，说明为什么确认可以安全重试。");
      return;
    }
    setBusy("retry");
    setError(null);
    setNotice(null);
    const operation = `retry:${selected.id}`;
    try {
      const result = await retryExecution(
        selected.id,
        keyFor(operation, "retry"),
        operator.trim(),
        reason,
      );
      delete pendingKeys.current[operation];
      rememberExecutionResult(result);
      await reloadAll();
      const latestAction = result.actions.at(-1);
      if (latestAction?.status === "failed") {
        setError(`重试仍被平台明确拒绝：${latestAction.error ?? result.last_error ?? "未提供原因"}。理由已保留，可修复后再次重试。`);
      } else if (UNCERTAIN.includes(result.status)) {
        setNotice("重试结果未知，已进入待对账；请先读回平台结果，系统不会自动再次发送。");
      } else {
        setRetryReason("");
        setNotice(`重试成功，平台状态为 ${executionStatusLabel(result.status)}，外部编号 ${result.external_id ?? "待确认"}。`);
      }
    } catch (caught) {
      setError(`${getErrorMessage(caught)} 本次网络重试会复用同一个幂等键。`);
    } finally {
      setBusy(null);
    }
  }

  /** 上报库存并展示规则是自动暂停、自动恢复, 还是因人工暂停而保持不动. */
  async function handleInventory() {
    if (!selected || !operator.trim() || inventoryInput.trim() === "") {
      setError("请选择执行任务并填写有效库存数量与操作人。");
      return;
    }
    const quantity = Number(inventoryInput);
    if (!Number.isInteger(quantity) || quantity < 0) {
      setError("库存数量必须是非负整数。");
      return;
    }
    setBusy("inventory");
    setError(null);
    setNotice(null);
    // 只有当前仍处于暂停状态的记录才能被视为自动暂停，避免旧标记造成恢复提示误判。
    const wasAutoPaused = isPausedByInventory(selected);
    const operation = `inventory:${selected.id}:${quantity}`;
    try {
      const result = await updateExecutionInventory(
        selected.id,
        quantity,
        keyFor(operation, "inventory"),
        operator.trim(),
      );
      delete pendingKeys.current[operation];
      rememberExecutionResult(result);
      await reloadAll();
      if (quantity === 0 && result.status === "paused" && result.paused_by_inventory) {
        setNotice("库存为 0，库存规则已自动暂停商品并读回确认。");
      } else if (quantity > 0 && wasAutoPaused && result.status === "active") {
        setNotice("补货到账，库存规则已自动恢复可售并读回确认。");
      } else if (selected.status === "paused" && !wasAutoPaused) {
        setNotice("库存已上报。当前是人工暂停，库存规则不会自动恢复。");
      } else {
        setNotice(`库存已上报，当前状态为 ${executionStatusLabel(result.status)}。`);
      }
    } catch (caught) {
      setError(`${getErrorMessage(caught)} 可重试，本次库存操作会复用同一个幂等键。`);
    } finally {
      setBusy(null);
    }
  }

  /** 解析并提交批量库存清单, 展示每个 SKU 的自动决策或跳过原因. */
  async function handleBatchInventory() {
    if (!operator.trim()) {
      setError("请先填写当前操作人。");
      return;
    }
    let items;
    try {
      items = parseInventoryBatch(batchText);
    } catch (caught) {
      setError(getErrorMessage(caught));
      return;
    }
    setBusy("batch");
    setError(null);
    setNotice(null);
    const operation = `batch:${batchText}`;
    try {
      const response = await batchUpdateInventory(items, keyFor(operation, "batch"), operator.trim());
      delete pendingKeys.current[operation];
      setBatchResults(response.results);
      setNotice(`批量库存已处理 ${response.results.length} 个 SKU，请查看逐项结果。`);
      await reloadAll();
    } catch (caught) {
      setError(`${getErrorMessage(caught)} 可重试，本次批量操作会复用同一个幂等键。`);
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="execution-center" aria-labelledby="execution-heading">
      <header className="execution-hero">
        <div>
          <p className="eyebrow">PLATFORM EXECUTION CENTER</p>
          <h2 id="execution-heading">平台执行中心</h2>
          <p>
            提交已批准草稿、暂停、恢复并读回平台真实状态。
            {shopifyAvailable
              ? "可提交到内存模拟平台或显式启用的 Shopify 开发测试店，后者尚未完成真实店铺联调。"
              : "当前只连接内存模拟平台，不会操作真实店铺。"}
          </p>
        </div>
        <div className="execution-hero-right">
          <span className="platform-banner">{PLATFORM_BANNERS[selectedPlatform]}</span>
          <label className="operator-inline">
            <span>当前操作人</span>
            <input value={operator} onChange={(event) => onOperatorChange(event.target.value)} maxLength={100} disabled={busy !== null || batchRunning} />
          </label>
        </div>
      </header>

      {notice ? <div className="toast" role="status"><span>{notice}</span><button type="button" onClick={() => setNotice(null)} aria-label="关闭提示">✕</button></div> : null}
      {error ? <div className="action-error" role="alert">{error}</div> : null}

      <section className="execution-submit-panel">
        <div>
          <h3>提交内部定稿到{PLATFORM_LABELS[selectedPlatform]}</h3>
          <p>只有审核通过并形成内部定稿的草稿可以提交。同一幂等键重试不会重复创建平台商品。</p>
        </div>
        <div className="execution-submit-controls">
          <select
            className="platform-select"
            value={selectedPlatform}
            onChange={(event) => selectPlatform(event.target.value as ExecutionPlatform)}
            disabled={loading || catalogLoading || busy !== null || batchRunning || platformCapabilities.length === 0}
            aria-label="提交目标平台"
          >
            {platformCapabilities.length === 0 ? (
              <option value={selectedPlatform}>{PLATFORM_LABELS[selectedPlatform]}</option>
            ) : null}
            {platformCapabilities.map((item) => (
              <option key={item.platform} value={item.platform} disabled={!item.available}>
                {PLATFORM_LABELS[item.platform]}
                {item.available ? "" : "（未启用）"}
              </option>
            ))}
          </select>
          <select value={selectedTaskId} onChange={(event) => setSelectedTaskId(event.target.value)} disabled={busy !== null || batchRunning || availableTasks.length === 0} aria-label="选择已批准草稿">
            {availableTasks.length === 0 ? <option value="">暂无可提交的已批准草稿</option> : null}
            {availableTasks.map((task) => <option key={task.id} value={task.id}>{task.sku} · {task.product_name}</option>)}
          </select>
          <button className="primary-button" type="button" onClick={() => void handleSubmit()} disabled={busy !== null || batchRunning || !catalogReady || !selectedTaskId || !operator.trim() || !selectedPlatformAvailable}>{busy === "submit" ? "正在提交…" : `提交到${PLATFORM_LABELS[selectedPlatform]}`}</button>
          <button className="secondary-button" type="button" onClick={() => void reloadAll()} disabled={loading || catalogLoading || busy !== null || batchRunning}>{loading || catalogLoading ? "刷新中…" : "刷新"}</button>
        </div>
        {preflightResult ? (
          <div
            className={`execution-preflight-result ${preflightResult.item.submittable ? "passed" : "blocked"}`}
            role={preflightResult.item.submittable ? "status" : "alert"}
          >
            <strong>
              {preflightResult.item.submittable ? "发布前预检通过" : "发布前预检阻断"}
            </strong>
            <span>
              {preflightResult.item.submittable
                ? "当前任务满足提交条件，已进入正式提交流程。"
                : preflightIssueSummary(preflightResult.item)}
            </span>
          </div>
        ) : null}
      </section>

      <BatchSandboxSubmitPanel
        availableTasks={availableTasks}
        catalogReady={catalogReady}
        operator={operator}
        onExecutionChanged={rememberExecutionResult}
        onBatchCompleted={reloadAll}
        onRunningChange={setBatchRunning}
      />

      <details className="batch-inventory-panel">
        <summary>批量导入 ERP / 仓库库存清单</summary>
        <p>每行填写 <code>SKU,库存数量</code>。系统按 SKU 唯一匹配可售或暂停的 sandbox 执行任务；未知或归属不唯一的 SKU 会跳过并说明原因。</p>
        <textarea value={batchText} onChange={(event) => setBatchText(event.target.value)} rows={4} placeholder={"BTL-EXEC-001,0\nANOTHER-SKU,25"} disabled={busy !== null || batchRunning} />
        <div className="batch-actions"><button className="primary-button" type="button" onClick={() => void handleBatchInventory()} disabled={busy !== null || batchRunning || !operator.trim() || batchText.trim() === ""}>{busy === "batch" ? "正在批量执行规则…" : "导入库存并批量执行规则"}</button></div>
        {batchResults.length > 0 ? <div className="batch-results">{batchResults.map((result) => <div key={`${result.sku}-${result.quantity}`} className={`batch-result decision-${result.decision}`}><strong>{result.sku} · 库存 {result.quantity}</strong><span>{result.decision === "auto_paused" ? "自动暂停" : result.decision === "auto_resumed" ? "自动恢复" : result.decision === "unchanged" ? "无需动作" : "已跳过"}</span><p>{result.message}</p></div>)}</div> : null}
      </details>

      <section className="execution-filter-panel" aria-label="执行任务筛选">
        <div className="execution-filter-controls">
          <label>
            <span>平台</span>
            <select
              value={platformFilter}
              onChange={(event) => changeFilters(event.target.value as ExecutionPlatform | "", statusFilter)}
              disabled={busy !== null || batchRunning}
              aria-label="筛选平台"
            >
              <option value="">全部平台</option>
              <option value="sandbox">模拟平台执行记录</option>
              <option value="shopify">Shopify 执行记录</option>
            </select>
          </label>
          <label>
            <span>状态</span>
            <select
              value={statusFilter}
              onChange={(event) => changeFilters(platformFilter, event.target.value as ExecutionStatus | "")}
              disabled={busy !== null || batchRunning}
              aria-label="筛选状态"
            >
              <option value="">全部状态</option>
              {EXECUTION_STATUSES.map((status) => (
                <option key={status} value={status}>{executionStatusLabel(status)}</option>
              ))}
            </select>
          </label>
        </div>
        <div className="execution-quick-filters" role="group" aria-label="异常快捷定位">
          <span>快捷定位</span>
          {QUICK_FILTERS.map((quick) => (
            <button
              key={quick.status}
              type="button"
              className={statusFilter === quick.status ? "quick-filter active" : "quick-filter"}
              onClick={() => changeFilters(platformFilter, quick.status)}
              disabled={busy !== null || batchRunning}
              aria-pressed={statusFilter === quick.status}
            >
              {quick.label}
            </button>
          ))}
        </div>
        <div className="execution-filter-meta" aria-live="polite">
          <span>{loading ? "正在查询…" : `${total} 条${hasActiveFilters ? "筛选结果" : "执行任务"}`}</span>
          <span>{total === 0 ? "第 0 / 0 页" : `第 ${currentPage} / ${pageCount} 页`}</span>
          {hasActiveFilters ? (
            <button type="button" className="filter-clear-button" onClick={() => changeFilters("", "")} disabled={busy !== null || batchRunning}>
              清空筛选
            </button>
          ) : null}
        </div>
      </section>

      <div className="execution-layout">
        <aside className="execution-list" aria-label="平台执行任务列表">
          <div className="execution-list-head"><h3>执行任务</h3><span>{total} 条{hasActiveFilters ? "筛选结果" : ""}</span></div>
          {!loading && pageLoaded && !error && executions.length === 0 ? (
            <div className="queue-placeholder">
              {hasActiveFilters ? (
                <>
                  <strong>当前筛选没有匹配的执行任务</strong>
                  <span>可以切换平台或状态，或清空筛选查看全部执行记录。</span>
                </>
              ) : (
                <>
                  <strong>还没有平台执行任务</strong>
                  <span>先在上方选择一条已批准草稿提交到{PLATFORM_LABELS[selectedPlatform]}。</span>
                </>
              )}
            </div>
          ) : null}
          {executions.map((item) => (
            <button key={item.id} type="button" className={item.id === selectedId ? "execution-card selected" : "execution-card"} onClick={() => setSelectedId(item.id)}>
              <div className="execution-card-top">
                <span className="sku-chip">{item.sku}</span>
                <span className="execution-card-badges">
                  <span className={`execution-platform-chip platform-${item.platform}`}>{PLATFORM_SHORT_LABELS[item.platform]}</span>
                  <span className={`execution-status status-${item.status}`}>{executionStatusLabel(item.status)}</span>
                </span>
              </div>
              <strong>{item.external_id ?? "等待平台外部编号"}</strong>
              <small>草稿 v{item.listing_version} · {formatDateTime(item.updated_at)}</small>
            </button>
          ))}
          <nav className="execution-pagination" aria-label="执行任务分页">
            <button
              type="button"
              onClick={() => goToPage(Math.max(0, pageOffset - PAGE_SIZE))}
              disabled={loading || busy !== null || batchRunning || pageOffset === 0}
              aria-label="上一页"
            >
              上一页
            </button>
            <span>{total === 0 ? "第 0 / 0 页" : `第 ${currentPage} / ${pageCount} 页`}</span>
            <button
              type="button"
              onClick={() => goToPage(pageOffset + PAGE_SIZE)}
              disabled={loading || busy !== null || batchRunning || pageOffset + PAGE_SIZE >= total}
              aria-label="下一页"
            >
              下一页
            </button>
          </nav>
        </aside>

        <div className="execution-detail">
          {selected ? (
            <>
              <header className="execution-detail-head">
                <div>
                  <p className="eyebrow">EXECUTION · {selected.id.slice(0, 8).toUpperCase()}</p>
                  <h3>{selected.sku} · {executionStatusLabel(selected.status)}</h3>
                  <div className="execution-meta"><span>平台 {PLATFORM_LABELS[selected.platform]}</span><span>外部编号 {selected.external_id ?? "待确认"}</span><span>草稿版本 v{selected.listing_version}</span></div>
                </div>
                <div className="execution-buttons">
                  {selected.status === "active" && retryableAction !== "pause_listing" ? <button className="return-button" type="button" onClick={() => void handleAction("pause")} disabled={busy !== null || batchRunning || !operator.trim()}>{busy === "pause" ? "暂停中…" : "暂停商品"}</button> : null}
                  {selected.status === "paused" && retryableAction !== "resume_listing" ? <button className="approve-button" type="button" onClick={() => void handleAction("resume")} disabled={busy !== null || batchRunning || !operator.trim()}>{busy === "resume" ? "恢复中…" : "恢复商品"}</button> : null}
                  {UNCERTAIN.includes(selected.status) ? <button className="primary-button" type="button" onClick={() => void handleAction("reconcile")} disabled={busy !== null || batchRunning || !operator.trim()}>{busy === "reconcile" ? "对账中…" : "读回平台结果并核账"}</button> : null}
                </div>
              </header>
              {selected.last_error ? <div className="action-error">最近错误：{selected.last_error}</div> : null}
              {UNCERTAIN.includes(selected.status) ? <div className="reconcile-warning">平台结果未知，系统不会自动重发写入命令。请先点击“读回平台结果并核账”。</div> : null}
              {retryableAction && retryableLabel ? (
                <section className="execution-retry-panel" aria-label="重试失败动作">
                  <div>
                    <p className="eyebrow">CONTROLLED RETRY</p>
                    <h3>重试失败的{retryableLabel}动作</h3>
                    <p>平台已明确拒绝上一次{retryableLabel}且确认没有产生副作用。重试会留在当前执行任务中，追加新动作、幂等键和审计记录；结果未知时不会显示此入口。</p>
                  </div>
                  <label>
                    <span>重试原因（至少 2 个字符）</span>
                    <textarea value={retryReason} onChange={(event) => setRetryReason(event.target.value)} rows={2} maxLength={500} disabled={busy !== null || batchRunning} placeholder="说明已确认哪些失败条件已经修复，以及为什么重试不会重复写入平台。" />
                  </label>
                  <button className="primary-button" type="button" onClick={() => void handleRetry()} disabled={busy !== null || batchRunning || !operator.trim() || retryReason.trim().length < 2}>
                    {busy === "retry" ? `正在重试${retryableLabel}…` : `重试${retryableLabel}动作`}
                  </button>
                </section>
              ) : null}
              {selected.status === "active" || selected.status === "paused" ? (
                <section className="inventory-rule-panel">
                  <div>
                    <p className="eyebrow">INVENTORY AUTOMATION</p>
                    <h3>库存驱动的自动上下架</h3>
                    <p>库存为 0 自动暂停可售商品；补货后只恢复由库存规则暂停的商品，人工暂停不会被自动恢复。</p>
                    <div className="inventory-state">
                      <span>最近库存：{selected.inventory_quantity ?? "未上报"}</span>
                      <span>{isPausedByInventory(selected) ? "由库存规则暂停" : "非库存规则暂停"}</span>
                    </div>
                  </div>
                  <div className="inventory-controls">
                    <label><span>模拟库存数量</span><input type="number" min="0" step="1" value={inventoryInput} onChange={(event) => setInventoryInput(event.target.value)} disabled={busy !== null || batchRunning} /></label>
                    <button className="primary-button" type="button" onClick={() => void handleInventory()} disabled={busy !== null || batchRunning || !operator.trim()}>{busy === "inventory" ? "规则执行中…" : "上报库存并执行规则"}</button>
                  </div>
                </section>
              ) : null}
              <div className="execution-history-grid">
                <section className="panel">
                  <div className="panel-head"><h3>幂等动作记录</h3><span className="panel-count">{selected.actions.length} 个动作</span></div>
                  <div className="execution-action-list">
                    {selected.actions.map((action) => (
                      <div className="execution-action-card" key={action.id}>
                        <div><strong>{executionActionLabel(action.action_type)}</strong><span className={`action-result result-${action.status}`}>{executionActionStatusLabel(action.status)}</span></div>
                        <p>{action.actor} · {formatDateTime(action.updated_at)}</p>
                        <code>{action.idempotency_key}</code>
                        {action.error ? <small>错误：{action.error}</small> : null}
                      </div>
                    ))}
                  </div>
                </section>
                <section className="panel">
                  <div className="panel-head"><h3>执行审计时间线</h3><span className="panel-count">{selected.events.length} 条事件</span></div>
                  <ol className="execution-timeline">
                    {selected.events.map((event) => (
                      <li key={event.id}><span className="history-dot" aria-hidden="true" /><div><strong>{executionEventLabel(event.event_type)}</strong><p>{event.actor} · {formatDateTime(event.occurred_at)}</p>{event.detail ? <small>{event.detail}</small> : null}</div></li>
                    ))}
                  </ol>
                </section>
              </div>
            </>
          ) : (
            <div className="center-state">
              <strong>{hasActiveFilters ? "当前筛选没有可查看的执行任务" : "选择或提交一条执行任务"}</strong>
              <span>这里会显示平台外部编号、真实状态、失败原因和审计时间线。</span>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
