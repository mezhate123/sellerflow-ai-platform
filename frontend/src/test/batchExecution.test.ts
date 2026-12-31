// 批量 sandbox 提交规则测试: 验证候选过滤、结果分类、统计和可继续项边界.
import { describe, expect, it } from "vitest";

import {
  availableExecutionTasks,
  buildWaitingBatchItems,
  classifyBatchExecutionResult,
  countBatchExecutionItems,
  createBatchExecutionKey,
  retryableBatchItems,
} from "../batchExecution";
import type { ExecutionDetail, ExecutionStatus, ListingTaskSummary } from "../types";

/** 构造只包含筛选所需字段的执行记录. */
function execution(listingTaskId: string, status: ExecutionStatus): ExecutionDetail {
  return { listing_task_id: listingTaskId, status } as ExecutionDetail;
}

/** 构造只包含候选列表所需字段的已批准任务摘要. */
function task(id: string, sku = id.toUpperCase()): ListingTaskSummary {
  return { id, sku, product_name: `商品 ${id}` } as ListingTaskSummary;
}

describe("批量 sandbox 提交规则", () => {
  it("只保留没有有效执行任务的已批准草稿, 明确失败允许重试", () => {
    const failed = execution("failed-task", "failed");
    const active = execution("active-task", "active");
    const reconciling = execution("unknown-task", "reconciling");
    const tasks = [task("new-task"), task("failed-task"), task("active-task"), task("unknown-task")];

    expect(availableExecutionTasks(tasks, [failed, active, reconciling]).map((item) => item.id)).toEqual([
      "new-task",
      "failed-task",
    ]);
  });

  it("成功、明确失败和待对账分别决定是否可继续及是否保留幂等键", () => {
    const base = { id: "execution-1", external_id: "sandbox-1", last_error: null } as ExecutionDetail;

    expect(classifyBatchExecutionResult({ ...base, status: "active" })).toMatchObject({
      status: "success",
      retryable: false,
      retainKey: false,
    });
    expect(classifyBatchExecutionResult({ ...base, status: "failed", last_error: "供应商拒绝" })).toMatchObject({
      status: "failed",
      retryable: true,
      retainKey: false,
      message: "平台明确拒绝：供应商拒绝",
    });
    expect(classifyBatchExecutionResult({ ...base, status: "reconciling" })).toMatchObject({
      status: "failed",
      retryable: false,
      retainKey: false,
    });
  });

  it("统计逐项状态并只把等待、明确失败和网络未确认项放入继续列表", () => {
    const waiting = buildWaitingBatchItems([task("waiting")])[0];
    const [success, definitiveFailure, networkFailure, unknown] = [
      { ...waiting, taskId: "success", status: "success" as const, retryable: false },
      { ...waiting, taskId: "definitive", status: "failed" as const, retryable: true },
      { ...waiting, taskId: "network", status: "failed" as const, retryable: true },
      { ...waiting, taskId: "unknown", status: "failed" as const, retryable: false },
    ];
    const items = [waiting, success, definitiveFailure, networkFailure, unknown];

    expect(countBatchExecutionItems(items)).toMatchObject({ total: 5, waiting: 1, success: 1, failed: 3, settled: 4 });
    expect(retryableBatchItems(items).map((item) => item.taskId)).toEqual([
      "waiting",
      "definitive",
      "network",
    ]);
  });

  it("幂等键包含草稿身份且不同生成结果互相独立", () => {
    const first = createBatchExecutionKey("task/a");
    const second = createBatchExecutionKey("task/a");

    expect(first).toMatch(/^batch-submit-task-a-[A-Za-z0-9-]+$/);
    expect(first).not.toBe(second);
  });
});
