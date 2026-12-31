// 批量 sandbox 提交规则: 管理独立幂等键、逐项结果分类、有效任务过滤与可继续项.
import type {
  ExecutionDetail,
  ExecutionStatus,
  ListingTaskSummary,
} from "./types";

// 每五份形成一个并发小批次, 用户停止时等待当前小批次全部落定再结束.
export const BATCH_EXECUTION_CHUNK_SIZE = 5;

export type BatchExecutionItemStatus = "waiting" | "submitting" | "success" | "failed";

export interface BatchExecutionItem {
  taskId: string;
  sku: string;
  productName: string;
  status: BatchExecutionItemStatus;
  /** 调用后端前生成; 网络结果不确定时保留给下一次重试复用. */
  idempotencyKey: string | null;
  executionId: string | null;
  externalId: string | null;
  message: string;
  /** 只有明确失败或网络未确认项可以继续; 待对账项必须先人工对账. */
  retryable: boolean;
}

export interface BatchExecutionResultClassification {
  status: Extract<BatchExecutionItemStatus, "success" | "failed">;
  retryable: boolean;
  retainKey: boolean;
  message: string;
}

export interface BatchExecutionCounts {
  total: number;
  waiting: number;
  submitting: number;
  success: number;
  failed: number;
  settled: number;
}

/** 判断已批准草稿是否尚无有效执行任务; 只有 failed 执行允许重新发起. */
export function isDraftAvailableForExecution(
  taskId: string,
  executions: ExecutionDetail[],
): boolean {
  return !executions.some(
    (item) => item.listing_task_id === taskId && executionStatusIsEffective(item.status),
  );
}

/** 为一份草稿生成独立幂等键; taskId 与随机值共同避免不同草稿共享重试身份. */
export function createBatchExecutionKey(taskId: string): string {
  const random =
    typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const safeTaskId = taskId.replace(/[^A-Za-z0-9._:-]/g, "-").slice(0, 48);
  return `batch-submit-${safeTaskId}-${random}`;
}

/** 把已选草稿转换为等待项, 此时尚未生成或占用任何异步提交结果. */
export function buildWaitingBatchItems(tasks: ListingTaskSummary[]): BatchExecutionItem[] {
  return tasks.map((task) => ({
    taskId: task.id,
    sku: task.sku,
    productName: task.product_name,
    status: "waiting",
    idempotencyKey: null,
    executionId: null,
    externalId: null,
    message: "等待提交",
    retryable: true,
  }));
}

/** 根据后端 HTTP 成功响应划分逐项结果, 不把结果未知误报为可盲目重试. */
export function classifyBatchExecutionResult(
  result: ExecutionDetail,
): BatchExecutionResultClassification {
  if (result.status === "active") {
    return {
      status: "success",
      retryable: false,
      retainKey: false,
      message: "平台已确认状态为 active（可售）",
    };
  }
  if (result.status === "failed") {
    return {
      status: "failed",
      retryable: true,
      // 后端已用这个键保存明确失败; 新一次提交尝试必须使用新键, 否则只会读回旧失败.
      retainKey: false,
      message: `平台明确拒绝：${result.last_error ?? "请查看执行详情"}`,
    };
  }
  if (result.status === "reconciling") {
    return {
      status: "failed",
      retryable: false,
      retainKey: false,
      message: "平台结果未知，请先在执行任务列表中对账，不能直接重复提交",
    };
  }
  return {
    status: "failed",
    retryable: false,
    retainKey: false,
    message: `提交返回了未确认状态 ${result.status}，请在执行任务列表核对`,
  };
}

/** 统计各状态数量供进度条与批次汇总使用. */
export function countBatchExecutionItems(items: BatchExecutionItem[]): BatchExecutionCounts {
  const count = (status: BatchExecutionItemStatus) =>
    items.filter((item) => item.status === status).length;
  const success = count("success");
  const failed = count("failed");
  return {
    total: items.length,
    waiting: count("waiting"),
    submitting: count("submitting"),
    success,
    failed,
    settled: success + failed,
  };
}

/** 只返回明确失败或尚未处理项; 成功与待对账项不会进入继续列表. */
export function retryableBatchItems(items: BatchExecutionItem[]): BatchExecutionItem[] {
  return items.filter(
    (item) =>
      item.status === "waiting" || (item.status === "failed" && item.retryable),
  );
}

/** 生成执行中心候选列表; 有效执行包含除明确失败外的所有本地状态. */
export function availableExecutionTasks(
  approvedTasks: ListingTaskSummary[],
  executions: ExecutionDetail[],
): ListingTaskSummary[] {
  return approvedTasks.filter((task) => isDraftAvailableForExecution(task.id, executions));
}

/** 为逐项结果的视觉样式提供稳定状态类名, 不改变后端执行状态语义. */
export function executionStatusIsEffective(status: ExecutionStatus): boolean {
  return status !== "failed";
}
