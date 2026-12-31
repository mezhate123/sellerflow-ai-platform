// 页面展示用的中文标签和时间格式, 与后端枚举值保持稳定映射.
import type {
  ExecutionActionStatus,
  ExecutionActionType,
  ExecutionDetail,
  ExecutionStatus,
  ListingDataSource,
  ListingTaskPriority,
  ReviewEventType,
  TaskStatus,
  InventoryBatchItem,
} from "./types";

/** 任务资料真实来源的中文名称, 明确区分业务试用和内部规则验证. */
export const DATA_SOURCE_LABELS: Record<ListingDataSource, string> = {
  real_trial: "真实试用",
  constructed_sample: "构造样例",
  test: "测试",
  legacy_unclassified: "历史未分类",
};

/** 审核任务优先级的中文名称, 与后端枚举保持稳定映射. */
export const PRIORITY_LABELS: Record<ListingTaskPriority, string> = {
  low: "低",
  normal: "普通",
  high: "高",
  urgent: "紧急",
};

/** 返回任务优先级的中文名称. */
export function priorityLabel(priority: ListingTaskPriority): string {
  return PRIORITY_LABELS[priority];
}

/** 审核任务状态的中文名称. */
export const STATUS_LABELS: Record<TaskStatus, string> = {
  needs_review: "待审核",
  approved: "已通过",
  returned: "已退回",
};

/** 常见商品事实字段的中文名称, 未登记的字段直接显示原始字段名. */
const FIELD_LABELS: Record<string, string> = {
  product_name: "商品名称",
  brand: "品牌",
  model_number: "型号",
  category: "类目",
  material: "材质",
  color: "颜色",
  capacity: "容量",
  size: "尺码或规格",
  dimensions: "尺寸",
  weight: "重量",
  package_contents: "包装清单",
  certifications: "认证资料",
  warranty: "保修信息",
  care_instructions: "养护说明",
  origin: "产地",
  target_audience: "适用人群",
  features: "结构或功能特点",
  insulation_duration: "保温时长",
};

/** 返回字段的中文名称, 不在词表中的新增字段保留代码名方便追溯. */
export function fieldLabel(field: string): string {
  return FIELD_LABELS[field] ?? field;
}

/** 返回任务状态的中文名称. */
export function statusLabel(status: TaskStatus): string {
  return STATUS_LABELS[status];
}

/** 把操作历史中的草稿顶层字段名转换为中文. */
export function draftFieldLabel(field: string): string {
  const labels: Record<string, string> = {
    title: "商品标题",
    key_points: "卖点",
    description: "商品描述",
    search_terms: "搜索关键词",
    attributes: "结构化属性",
  };
  return labels[field] ?? field;
}

/** 返回审核操作事件的中文名称. */
export function eventLabel(eventType: ReviewEventType): string {
  const labels: Record<ReviewEventType, string> = {
    created: "AI 生成草稿",
    draft_edited: "人工保存修改",
    approved: "审核通过",
    returned: "退回修改",
    reopened: "重新打开修订",
    assigned: "分配负责人",
    unassigned: "取消负责人",
    plan_updated: "调整任务计划",
  };
  return labels[eventType];
}

/** 把 ISO 时间显示为本地中文日期时间, 无效输入原样返回. */
export function formatDateTime(value: string | null): string {
  if (!value) {
    return "-";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

/** 把搜索词输入框中的英文逗号、中文逗号或换行拆成数组并去除空白项. */
export function parseSearchTerms(value: string): string[] {
  return value
    .split(/[,\n\uFF0C]+/)
    .map((term) => term.trim())
    .filter((term) => term.length > 0);
}

/** 把搜索词数组还原为输入框中的可编辑文本. */
export function formatSearchTerms(terms: string[]): string {
  return terms.join(", ");
}

/** 把风险位置编码转换为运营能看懂的区域名称. */
export function sectionLabel(section: string): string {
  if (section === "title") {
    return "标题";
  }
  if (section === "description") {
    return "商品描述";
  }
  const pointMatch = /^key_points\[(\d+)\]$/.exec(section);
  if (pointMatch) {
    return `卖点 ${Number(pointMatch[1]) + 1}`;
  }
  const searchTermMatch = /^search_terms\[(\d+)\]$/.exec(section);
  if (searchTermMatch) {
    return `搜索词 ${Number(searchTermMatch[1]) + 1}`;
  }
  const attributeMatch = /^attributes\[(\d+)\]$/.exec(section);
  if (attributeMatch) {
    return `结构化属性 ${Number(attributeMatch[1]) + 1}`;
  }
  return section;
}

/** 把平台执行状态转换为运营可读中文. */
export function executionStatusLabel(status: ExecutionStatus): string {
  const labels: Record<ExecutionStatus, string> = {
    submitting: "提交中",
    active: "可售中",
    pausing: "暂停中",
    paused: "已暂停",
    resuming: "恢复中",
    reconciling: "待对账",
    failed: "执行失败",
  };
  return labels[status];
}

/** 判断执行任务当前是否确实由库存规则暂停; 状态已恢复时忽略历史遗留标记. */
export function isPausedByInventory(
  execution: Pick<ExecutionDetail, "status" | "paused_by_inventory">,
): boolean {
  return execution.status === "paused" && execution.paused_by_inventory;
}

/** 返回平台动作类型的中文名称. */
export function executionActionLabel(action: ExecutionActionType): string {
  const labels: Record<ExecutionActionType, string> = {
    submit_listing: "提交上架",
    pause_listing: "暂停商品",
    resume_listing: "恢复商品",
    reconcile: "结果对账",
  };
  return labels[action];
}

/** 返回单个平台动作结果的中文名称. */
export function executionActionStatusLabel(status: ExecutionActionStatus): string {
  const labels: Record<ExecutionActionStatus, string> = {
    pending: "处理中",
    succeeded: "已确认",
    failed: "失败",
    unknown: "结果未知",
  };
  return labels[status];
}

/** 把后端审计事件编码转换为中文, 未登记事件保留原值. */
export function executionEventLabel(eventType: string): string {
  const labels: Record<string, string> = {
    submission_requested: "已记录提交意图",
    submission_confirmed: "提交成功并读回确认",
    submission_failed: "提交被明确拒绝",
    submission_unknown: "提交结果未知, 等待对账",
    pause_requested: "已记录暂停意图",
    pause_confirmed: "暂停成功并读回确认",
    pause_failed: "暂停被明确拒绝",
    pause_unknown: "暂停结果未知, 等待对账",
    resume_requested: "已记录恢复意图",
    resume_confirmed: "恢复成功并读回确认",
    resume_failed: "恢复被明确拒绝",
    resume_unknown: "恢复结果未知, 等待对账",
    reconciliation_started: "开始读回平台状态",
    reconciliation_completed: "对账完成",
    reconciliation_deferred: "暂时无法读回, 继续待对账",
    retry_requested: "确认无副作用后发起重试",
    inventory_reported: "库存已上报并按规则评估",
  };
  return labels[eventType] ?? eventType;
}

/** 解析每行 `SKU,数量` 的库存清单, 支持英文逗号、中文逗号或制表符. */
export function parseInventoryBatch(value: string): InventoryBatchItem[] {
  const items: InventoryBatchItem[] = [];
  const lines = value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  for (const [index, line] of lines.entries()) {
    const parts = line.split(/[,，\t]/).map((part) => part.trim());
    if (parts.length !== 2) {
      throw new Error(`第 ${index + 1} 行格式错误, 应为 SKU,库存数量`);
    }
    const quantity = Number(parts[1]);
    if (!parts[0] || !Number.isInteger(quantity) || quantity < 0) {
      throw new Error(`第 ${index + 1} 行 SKU 或库存数量无效`);
    }
    items.push({ sku: parts[0], quantity });
  }
  if (items.length === 0) {
    throw new Error("请至少输入一行库存清单");
  }
  return items;
}
