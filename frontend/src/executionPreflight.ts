// 发布前预检协议清洗: 严格校验响应结构, 丢弃后端自由文本并生成固定中文原因.
import { ApiError } from "./api";
import type {
  ExecutionPlatform,
  ExecutionPreflightIssueCode,
  SafeExecutionPreflightIssue,
  SafeExecutionPreflightResult,
} from "./types";

/** 一次预检请求允许携带的最大任务数量, 与后端约束保持一致. */
export const EXECUTION_PREFLIGHT_BATCH_SIZE = 50;

/** 协议异常时统一展示的安全中文提示, 不包含原始响应片段. */
export const EXECUTION_PREFLIGHT_PROTOCOL_ERROR =
  "发布前预检响应格式异常，已阻止提交。";

/** 无法分类的预检异常统一使用固定中文, 避免回显底层错误正文. */
export const EXECUTION_PREFLIGHT_UNKNOWN_ERROR =
  "发布前预检暂时不可用，已阻止提交，请稍后重试。";

const ISSUE_MESSAGES: Record<ExecutionPreflightIssueCode, string> = {
  listing_task_not_found: "审核任务不存在",
  listing_task_not_approved: "审核任务尚未批准",
  approved_version_not_current: "已批准版本不是当前版本",
  effective_execution_exists: "该草稿已有有效执行任务",
  platform_unavailable: "目标平台未装配可用适配器",
  approved_payload_invalid: "定稿无法构造可提交的平台白名单载荷",
};

const KNOWN_ISSUE_CODES = new Set<string>(Object.keys(ISSUE_MESSAGES));
const UNKNOWN_ISSUE_MESSAGE = "发布前预检发现未识别的阻断问题";
const TASK_ID_PATTERN = /^[A-Za-z0-9._:-]{1,100}$/;
const AUTH_ERROR_MESSAGE = "发布前预检未通过身份或权限校验，已阻止提交，请重新登录或联系管理员。";
const INVALID_REQUEST_MESSAGE = "发布前预检请求参数无效，已阻止提交。";

/** 判断值是否为只含普通对象原型的记录, 防止数组或异常对象伪装响应. */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 检查对象字段集合与协议完全一致, 不接受缺字段或额外字段. */
function hasExactKeys(value: Record<string, unknown>, expected: string[]): boolean {
  const actual = Object.keys(value).sort();
  const sortedExpected = [...expected].sort();
  return (
    actual.length === sortedExpected.length
    && actual.every((key, index) => key === sortedExpected[index])
  );
}

/** 校验任务编号非空、唯一且格式正确, 可按接口上限区分单次请求与本地拆分. */
function assertPreflightTaskIdSet(taskIds: string[], enforceBatchLimit: boolean): void {
  if (
    taskIds.length < 1
    || (enforceBatchLimit && taskIds.length > EXECUTION_PREFLIGHT_BATCH_SIZE)
    || new Set(taskIds).size !== taskIds.length
    || taskIds.some((taskId) => !TASK_ID_PATTERN.test(taskId))
  ) {
    throw new Error(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
  }
}

/** 校验单次预检参数满足 1 至 50 项且格式正确, 不把非法内容发送给后端. */
export function assertPreflightTaskIds(taskIds: string[]): void {
  assertPreflightTaskIdSet(taskIds, true);
}

/** 按 50 项上限稳定拆分任务编号, 保持批次内和批次间的原始顺序. */
export function splitPreflightTaskIds(taskIds: string[]): string[][] {
  // 批量入口允许超过 50 项, 先完整校验输入, 再稳定拆成接口可接受的片段.
  assertPreflightTaskIdSet(taskIds, false);
  const chunks: string[][] = [];
  for (let offset = 0; offset < taskIds.length; offset += EXECUTION_PREFLIGHT_BATCH_SIZE) {
    chunks.push(taskIds.slice(offset, offset + EXECUTION_PREFLIGHT_BATCH_SIZE));
  }
  return chunks;
}

/** 解析单个问题并只返回固定中文; 未知稳定码折叠为统一阻断项. */
function parseIssue(value: unknown): SafeExecutionPreflightIssue {
  if (
    !isRecord(value)
    || !hasExactKeys(value, ["code", "message"])
    || typeof value.code !== "string"
    || typeof value.message !== "string"
  ) {
    throw new Error(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
  }
  if (KNOWN_ISSUE_CODES.has(value.code)) {
    const code = value.code as ExecutionPreflightIssueCode;
    return { code, message: ISSUE_MESSAGES[code] };
  }
  return { code: "unknown_preflight_issue", message: UNKNOWN_ISSUE_MESSAGE };
}

/**
 * 严格校验并清洗预检响应.
 *
 * 响应中的平台、数量和顺序必须与请求完全一致; 任一不一致、布尔结论矛盾或
 * 重复问题码都按协议异常拒绝, 且只抛出固定中文, 不回显原始响应内容.
 */
export function parseExecutionPreflightResponse(
  value: unknown,
  expectedPlatform: ExecutionPlatform,
  expectedTaskIds: string[],
): SafeExecutionPreflightResult {
  assertPreflightTaskIds(expectedTaskIds);
  if (
    !isRecord(value)
    || !hasExactKeys(value, ["platform", "submittable", "items"])
    || value.platform !== expectedPlatform
    || typeof value.submittable !== "boolean"
    || !Array.isArray(value.items)
    || value.items.length !== expectedTaskIds.length
  ) {
    throw new Error(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
  }

  const items = value.items.map((rawItem, index) => {
    if (
      !isRecord(rawItem)
      || !hasExactKeys(rawItem, ["listing_task_id", "submittable", "issues"])
      || rawItem.listing_task_id !== expectedTaskIds[index]
      || typeof rawItem.submittable !== "boolean"
      || !Array.isArray(rawItem.issues)
    ) {
      throw new Error(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
    }

    const issues = rawItem.issues.map(parseIssue);
    const rawCodes = rawItem.issues.map((issue) =>
      isRecord(issue) && typeof issue.code === "string" ? issue.code : "",
    );
    if (new Set(rawCodes).size !== rawCodes.length) {
      throw new Error(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
    }
    if (rawItem.submittable !== (issues.length === 0)) {
      throw new Error(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
    }

    // 多个未知代码统一折叠后只保留一次, 避免重复展示相同固定原因.
    const seenSafeCodes = new Set<string>();
    const safeIssues = issues.filter((issue) => {
      if (seenSafeCodes.has(issue.code)) return false;
      seenSafeCodes.add(issue.code);
      return true;
    });
    return {
      listing_task_id: rawItem.listing_task_id,
      submittable: rawItem.submittable,
      issues: safeIssues,
    };
  });

  const allSubmittable = items.every((item) => item.submittable);
  if (value.submittable !== allSubmittable) {
    throw new Error(EXECUTION_PREFLIGHT_PROTOCOL_ERROR);
  }
  return {
    platform: expectedPlatform,
    submittable: value.submittable,
    items,
  };
}

/** 只有旧幂等键可复用且仅命中“已有有效执行”时, 才允许读回既有结果. */
export function canReplayExistingExecution(
  item: SafeExecutionPreflightResult["items"][number],
  hasExistingKey: boolean,
): boolean {
  return (
    hasExistingKey
    && item.issues.length > 0
    && item.issues.every((issue) => issue.code === "effective_execution_exists")
  );
}

/** 把逐项固定原因合并为稳定中文消息, 不拼接任何后端自由文本. */
export function preflightIssueSummary(
  item: SafeExecutionPreflightResult["items"][number],
): string {
  return item.issues.map((issue) => issue.message).join("；");
}

/** 把预检异常转换成固定安全提示, 不向界面透传响应正文或底层异常. */
export function preflightErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401 || error.status === 403) {
      return AUTH_ERROR_MESSAGE;
    }
    if (error.status === 422) {
      return INVALID_REQUEST_MESSAGE;
    }
    return EXECUTION_PREFLIGHT_UNKNOWN_ERROR;
  }
  if (error instanceof Error && error.message === EXECUTION_PREFLIGHT_PROTOCOL_ERROR) {
    return EXECUTION_PREFLIGHT_PROTOCOL_ERROR;
  }
  return EXECUTION_PREFLIGHT_UNKNOWN_ERROR;
}
