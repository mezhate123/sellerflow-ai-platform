// 审核队列个人保存视图的本地存储与校验规则; 不调用后端接口, 并按登录用户隔离数据.
import type { TaskQueueControls } from "./components/QueueSidebar";

/** 本地数据结构版本; 结构变化时递增, 旧版本数据只忽略而不自动覆盖. */
export const REVIEW_SAVED_VIEWS_VERSION = 1;
/** 单个视图名称允许的最大字符数, 防止异常长名称占满浏览器本地存储. */
export const MAX_REVIEW_SAVED_VIEW_NAME_LENGTH = 40;

const MAX_QUERY_LENGTH = 200;
const DATA_SOURCE_VALUES = [
  "",
  "real_trial",
  "constructed_sample",
  "test",
  "legacy_unclassified",
] as const;
const BOOLEAN_FILTER_VALUES = ["any", "yes", "no"] as const;
const ASSIGNMENT_VALUES = ["any", "mine", "unassigned"] as const;
const PRIORITY_VALUES = ["", "low", "normal", "high", "urgent"] as const;
const OVERDUE_VALUES = ["any", "overdue", "not_overdue"] as const;
const SORT_VALUES = [
  "updated_desc",
  "updated_asc",
  "risk_desc",
  "missing_desc",
  "due_asc",
  "priority_desc",
] as const;

const CORRUPT_DATA_WARNING = "本地保存视图数据已损坏，已忽略且未覆盖原数据。";
const OLD_DATA_WARNING = "本地保存视图数据版本过期或不受支持，已忽略且未覆盖原数据。";
const PARTIAL_DATA_WARNING = "已忽略部分损坏的本地保存视图数据，其余视图仍可正常使用。";

/** 浏览器本地存储的最小接口, 便于测试替换且不依赖完整 Storage 实现. */
export interface SavedViewsStorage {
  getItem: (key: string) => string | null;
  setItem: (key: string, value: string) => void;
}

/** 持久化到浏览器的一条个人队列视图. */
export interface SavedReviewView {
  id: string;
  name: string;
  controls: TaskQueueControls;
}

/** 读取结果始终可用; warning 用于提示损坏、旧版本或存储不可用. */
export interface SavedViewsLoadResult {
  views: SavedReviewView[];
  warning: string | null;
}

/** 保存、重命名或删除的结果; 失败时不返回新列表, 避免调用方误覆盖现有视图. */
export type SavedViewsMutationResult =
  | {
      ok: true;
      views: SavedReviewView[];
      affectedView: SavedReviewView | null;
    }
  | {
      ok: false;
      error: string;
    };

/** 判断未知 JSON 值是否为可安全读取字段的对象. */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 判断字符串是否属于允许值集合, 防止损坏数据注入无效筛选参数. */
function isAllowedValue<Value extends string>(
  values: readonly Value[],
  value: unknown,
): value is Value {
  return typeof value === "string" && (values as readonly string[]).includes(value);
}

/** 获取浏览器 localStorage; 禁用或受隐私策略限制时返回 null. */
function getBrowserStorage(): SavedViewsStorage | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

/** 解析调用方显式传入的存储替身; 只有未传参数时才访问浏览器 localStorage. */
function resolveStorage(storage?: SavedViewsStorage | null): SavedViewsStorage | null {
  return storage === undefined ? getBrowserStorage() : storage;
}

/** 生成按用户隔离的存储键; 用户编号经过转义, 避免特殊字符改变命名空间. */
export function getReviewSavedViewsStorageKey(userId: string): string {
  return `sellerflow.review-saved-views.v${REVIEW_SAVED_VIEWS_VERSION}:${encodeURIComponent(userId)}`;
}

/** 规范视图名称, 只移除首尾空白, 保留用户输入的内部文字. */
function normalizeViewName(name: string): string {
  return name.trim();
}

/** 校验名称并返回中文错误; 空名称、超长名称在此拦截. */
function validateViewName(rawName: string): { name: string; error: string | null } {
  const name = normalizeViewName(rawName);
  if (!name) {
    return { name, error: "请输入视图名称。" };
  }
  if (name.length > MAX_REVIEW_SAVED_VIEW_NAME_LENGTH) {
    return {
      name,
      error: `视图名称不能超过 ${MAX_REVIEW_SAVED_VIEW_NAME_LENGTH} 个字符。`,
    };
  }
  return { name, error: null };
}

/** 忽略大小写比较名称, 防止仅大小写不同的视图造成选择歧义. */
function sameViewName(left: string, right: string): boolean {
  return left.toLowerCase() === right.toLowerCase();
}

/** 严格解析八项队列条件和排序; 任一字段非法时整条视图作废. */
function parseTaskQueueControls(value: unknown): TaskQueueControls | null {
  if (!isRecord(value) || typeof value.q !== "string") {
    return null;
  }
  const q = value.q.trim();
  if (q.length > MAX_QUERY_LENGTH) {
    return null;
  }
  if (
    !isAllowedValue(DATA_SOURCE_VALUES, value.dataSource) ||
    !isAllowedValue(BOOLEAN_FILTER_VALUES, value.risk) ||
    !isAllowedValue(BOOLEAN_FILTER_VALUES, value.missing) ||
    !isAllowedValue(SORT_VALUES, value.sort) ||
    !isAllowedValue(ASSIGNMENT_VALUES, value.assignment) ||
    !isAllowedValue(PRIORITY_VALUES, value.priority) ||
    !isAllowedValue(OVERDUE_VALUES, value.overdue)
  ) {
    return null;
  }
  return {
    q,
    dataSource: value.dataSource,
    risk: value.risk,
    missing: value.missing,
    sort: value.sort,
    assignment: value.assignment,
    priority: value.priority,
    overdue: value.overdue,
  };
}

/** 判断两组队列条件是否完全一致, 用于确认当前显示的已保存视图仍然有效. */
export function queueControlsEqual(
  left: TaskQueueControls,
  right: TaskQueueControls,
): boolean {
  return (
    left.q === right.q &&
    left.dataSource === right.dataSource &&
    left.risk === right.risk &&
    left.missing === right.missing &&
    left.sort === right.sort &&
    left.assignment === right.assignment &&
    left.priority === right.priority &&
    left.overdue === right.overdue
  );
}

/** 解析一条已保存视图; 无效名称、编号或条件返回 null, 由上层只忽略该条. */
function parseSavedReviewView(value: unknown): SavedReviewView | null {
  if (!isRecord(value) || typeof value.id !== "string") {
    return null;
  }
  const id = value.id.trim();
  if (!id || id.length > 100 || typeof value.name !== "string") {
    return null;
  }
  const { name, error } = validateViewName(value.name);
  const controls = parseTaskQueueControls(value.controls);
  if (error || controls === null) {
    return null;
  }
  return { id, name, controls };
}

/** 解析带版本号的本地载荷; 单条损坏时保留其余有效视图并提示用户. */
function parseStoredPayload(raw: string): SavedViewsLoadResult {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { views: [], warning: CORRUPT_DATA_WARNING };
  }

  // 早期草稿可能没有版本号或直接保存数组, 统一按旧版本忽略而不猜测迁移.
  if (!isRecord(parsed) || !("version" in parsed)) {
    return { views: [], warning: OLD_DATA_WARNING };
  }
  if (parsed.version !== REVIEW_SAVED_VIEWS_VERSION) {
    return { views: [], warning: OLD_DATA_WARNING };
  }
  if (!Array.isArray(parsed.views)) {
    return { views: [], warning: CORRUPT_DATA_WARNING };
  }

  const views: SavedReviewView[] = [];
  const seenIds = new Set<string>();
  const seenNames = new Set<string>();
  let skipped = 0;
  for (const item of parsed.views) {
    const view = parseSavedReviewView(item);
    if (
      view === null ||
      seenIds.has(view.id) ||
      seenNames.has(view.name.toLowerCase())
    ) {
      skipped += 1;
      continue;
    }
    seenIds.add(view.id);
    seenNames.add(view.name.toLowerCase());
    views.push(view);
  }
  return {
    views,
    warning: skipped > 0 ? PARTIAL_DATA_WARNING : null,
  };
}

/** 读取指定登录用户的保存视图; 不自动写入或清理原始数据, 避免读取失败时造成破坏. */
export function loadReviewSavedViews(
  userId: string,
  storage?: SavedViewsStorage | null,
): SavedViewsLoadResult {
  const target = resolveStorage(storage);
  if (target === null) {
    return { views: [], warning: "浏览器本地存储不可用，无法读取保存视图。" };
  }
  try {
    const raw = target.getItem(getReviewSavedViewsStorageKey(userId));
    return raw === null ? { views: [], warning: null } : parseStoredPayload(raw);
  } catch {
    return { views: [], warning: "浏览器本地存储不可用，无法读取保存视图。" };
  }
}

/** 判断异常是否属于浏览器配额不足; 兼容标准和旧浏览器错误码. */
function isQuotaError(caught: unknown): boolean {
  if (!isRecord(caught) && !(caught instanceof Error)) {
    return false;
  }
  const error = caught as { name?: unknown; code?: unknown };
  return (
    error.name === "QuotaExceededError" ||
    error.name === "NS_ERROR_DOM_QUOTA_REACHED" ||
    error.code === 22 ||
    error.code === 1014
  );
}

/** 将写入异常转成中文提示; 所有失败都承诺已有视图未被修改. */
function getWriteError(caught: unknown, action: string): string {
  return isQuotaError(caught)
    ? `浏览器本地存储空间不足，无法${action}，已有视图未受影响。`
    : `浏览器本地存储不可用，无法${action}，已有视图未受影响。`;
}

/** 先验证存储可读再单次写入完整载荷, 保证异常时旧数据保持原样. */
function persistViews(
  userId: string,
  views: SavedReviewView[],
  action: string,
  storage?: SavedViewsStorage | null,
): string | null {
  const target = resolveStorage(storage);
  if (target === null) {
    return `浏览器本地存储不可用，无法${action}，已有视图未受影响。`;
  }
  const key = getReviewSavedViewsStorageKey(userId);
  try {
    // 先读取一次确认存储可访问; 某些受限环境允许写入却无法读取, 不能冒险覆盖旧数据.
    target.getItem(key);
    target.setItem(
      key,
      JSON.stringify({ version: REVIEW_SAVED_VIEWS_VERSION, views }),
    );
    return null;
  } catch (caught) {
    return getWriteError(caught, action);
  }
}

/** 生成浏览器可用的视图编号; 无 randomUUID 的旧环境使用时间与随机数回退. */
function createViewId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `view-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/** 保存当前八项队列条件; 名称校验和重复判断都在写入前完成. */
export function addReviewSavedView(
  userId: string,
  existingViews: SavedReviewView[],
  rawName: string,
  currentControls: TaskQueueControls,
  storage?: SavedViewsStorage | null,
): SavedViewsMutationResult {
  const { name, error } = validateViewName(rawName);
  if (error) {
    return { ok: false, error };
  }
  if (existingViews.some((view) => sameViewName(view.name, name))) {
    return { ok: false, error: "已存在同名视图，请使用其他名称。" };
  }
  const controls = parseTaskQueueControls(currentControls);
  if (controls === null) {
    return { ok: false, error: "当前筛选条件无法保存，请调整后重试。" };
  }

  const newView: SavedReviewView = { id: createViewId(), name, controls };
  const nextViews = [...existingViews, newView];
  const writeError = persistViews(userId, nextViews, "保存视图", storage);
  return writeError
    ? { ok: false, error: writeError }
    : { ok: true, views: nextViews, affectedView: newView };
}

/** 重命名视图并保持编号、条件和当前激活关系不变; 失败时不改原名称. */
export function renameReviewSavedView(
  userId: string,
  existingViews: SavedReviewView[],
  viewId: string,
  rawName: string,
  storage?: SavedViewsStorage | null,
): SavedViewsMutationResult {
  const target = existingViews.find((view) => view.id === viewId);
  if (!target) {
    return { ok: false, error: "要重命名的视图不存在。" };
  }
  const { name, error } = validateViewName(rawName);
  if (error) {
    return { ok: false, error };
  }
  if (
    existingViews.some(
      (view) => view.id !== viewId && sameViewName(view.name, name),
    )
  ) {
    return { ok: false, error: "已存在同名视图，请使用其他名称。" };
  }

  const renamed: SavedReviewView = { ...target, name };
  const nextViews = existingViews.map((view) =>
    view.id === viewId ? renamed : view,
  );
  const writeError = persistViews(userId, nextViews, "重命名视图", storage);
  return writeError
    ? { ok: false, error: writeError }
    : { ok: true, views: nextViews, affectedView: renamed };
}

/** 删除指定视图; 写入失败时返回中文错误且不向调用方发布半完成列表. */
export function deleteReviewSavedView(
  userId: string,
  existingViews: SavedReviewView[],
  viewId: string,
  storage?: SavedViewsStorage | null,
): SavedViewsMutationResult {
  if (!existingViews.some((view) => view.id === viewId)) {
    return { ok: false, error: "要删除的视图不存在。" };
  }
  const nextViews = existingViews.filter((view) => view.id !== viewId);
  const writeError = persistViews(userId, nextViews, "删除视图", storage);
  return writeError
    ? { ok: false, error: writeError }
    : { ok: true, views: nextViews, affectedView: null };
}
