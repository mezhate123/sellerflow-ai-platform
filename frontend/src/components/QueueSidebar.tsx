// 左侧审核队列: 支持状态、文本、来源、风险和缺失组合筛选, 以及排序、分页、刷新和选择任务.
import { useEffect, useState, type FormEvent } from "react";

import { DATA_SOURCE_LABELS, formatDateTime, PRIORITY_LABELS } from "../format";
import type {
  ListingDataSource,
  ListingTaskPriority,
  ListingTaskSort,
  ListingTaskSummary,
  TaskStatus,
} from "../types";
import type { SavedReviewView } from "../reviewSavedViews";
import SavedViewsPanel from "./SavedViewsPanel";
import StatusBadge from "./StatusBadge";
import TaskPlanBadges from "./TaskPlanBadges";

export type TaskFilter = TaskStatus | "all";
type BooleanFilter = "any" | "yes" | "no";

export interface TaskQueueControls {
  /** 已应用的 SKU/商品名搜索词. */
  q: string;
  /** 资料真实来源筛选; 空字符串表示全部. */
  dataSource: ListingDataSource | "";
  /** 是否命中风险文案. */
  risk: BooleanFilter;
  /** 是否存在缺失核心字段. */
  missing: BooleanFilter;
  /** 队列排序方式. */
  sort: ListingTaskSort;
  assignment: "any" | "mine" | "unassigned";
  /** 优先级筛选; 空字符串表示全部. */
  priority: ListingTaskPriority | "";
  /** 逾期 SLA 筛选. */
  overdue: "any" | "overdue" | "not_overdue";
}

export const EMPTY_QUEUE_CONTROLS: TaskQueueControls = {
  q: "",
  dataSource: "",
  risk: "any",
  missing: "any",
  sort: "updated_desc",
  assignment: "any",
  priority: "",
  overdue: "any",
};

interface QueueSidebarProps {
  /** 当前选中的状态筛选. */
  filter: TaskFilter;
  /** 当前筛选条件下的任务摘要. */
  tasks: ListingTaskSummary[];
  /** 当前选中的任务编号. */
  selectedId: string | null;
  /** 队列是否正在加载. */
  loading: boolean;
  /** 队列加载失败时的中文错误. */
  error: string | null;
  /** 当前组合条件过滤后的任务总数. */
  total: number;
  /** 当前从零开始的页码. */
  page: number;
  /** 每页任务数量. */
  pageSize: number;
  /** 当前已经应用的组合条件. */
  controls: TaskQueueControls;
  /** 当前登录用户编号, 用于把负责人显示为“我的任务”. */
  currentUserId: string;
  /** 已选择用于批量交接的已批准任务编号. */
  selectedForExport: ReadonlySet<string>;
  /** 正在生成批量定稿文件. */
  exporting: boolean;
  /** 批量导出失败时的中文错误. */
  exportError: string | null;
  /** 当前登录用户保存在浏览器本地的个人队列视图. */
  savedViews: SavedReviewView[];
  /** 当前正在使用的已保存视图编号; 手动修改队列条件后为空. */
  activeSavedViewId: string | null;
  /** 读取本地保存视图时的中文警告. */
  savedViewsWarning: string | null;
  /** 切换状态筛选. */
  onFilterChange: (filter: TaskFilter) => void;
  /** 应用新的组合筛选或排序条件. */
  onControlsChange: (controls: TaskQueueControls) => void;
  /** 切换队列页码. */
  onPageChange: (page: number) => void;
  /** 选择一条任务进入审核. */
  onSelect: (taskId: string) => void;
  /** 重新加载当前队列. */
  onRefresh: () => void;
  /** 打开新建任务窗口. */
  onNewTask: () => void;
  /** 打开批量导入窗口. */
  onBatchImport: () => void;
  /** 勾选或取消一个已批准任务. */
  onToggleExport: (taskId: string) => void;
  /** 选择或取消当前页全部可见的已批准任务. */
  onSelectPageForExport: (taskIds: string[], selected: boolean) => void;
  /** 下载所选定稿的 CSV 或 JSON 批量文件. */
  onBatchExport: (format: "csv" | "json") => void;
  /** 保存当前队列条件为个人视图; 成功返回 null. */
  onSaveView: (name: string) => string | null;
  /** 应用一条个人保存视图. */
  onApplyView: (view: SavedReviewView) => void;
  /** 重命名一条个人保存视图; 成功返回 null. */
  onRenameView: (viewId: string, name: string) => string | null;
  /** 删除一条个人保存视图; 成功返回 null. */
  onDeleteView: (viewId: string) => string | null;
}

const FILTERS: Array<{ value: TaskFilter; label: string }> = [
  { value: "needs_review", label: "待审核" },
  { value: "approved", label: "已通过" },
  { value: "returned", label: "已退回" },
  { value: "all", label: "全部" },
];

/** 展示状态筛选、任务卡片和新建入口的内部队列侧栏. */
export default function QueueSidebar({
  filter,
  tasks,
  selectedId,
  loading,
  error,
  total,
  page,
  pageSize,
  controls,
  currentUserId,
  selectedForExport,
  exporting,
  exportError,
  savedViews,
  activeSavedViewId,
  savedViewsWarning,
  onFilterChange,
  onControlsChange,
  onPageChange,
  onSelect,
  onRefresh,
  onNewTask,
  onBatchImport,
  onToggleExport,
  onSelectPageForExport,
  onBatchExport,
  onSaveView,
  onApplyView,
  onRenameView,
  onDeleteView,
}: QueueSidebarProps) {
  const [searchDraft, setSearchDraft] = useState(controls.q);

  // 清空条件或外部恢复筛选时同步输入框, 避免界面文本与真实请求不一致.
  useEffect(() => {
    setSearchDraft(controls.q);
  }, [controls.q]);

  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const displayedPage = Math.min(page + 1, totalPages);
  const advancedActive = Boolean(
    controls.q || controls.dataSource || controls.risk !== "any" || controls.missing !== "any" ||
      controls.sort !== "updated_desc" || controls.assignment !== "any" ||
      controls.priority !== "" || controls.overdue !== "any",
  );
  const exportSelectable = filter === "approved";
  const pageIds = tasks.map((task) => task.id);
  const visibleSelected = pageIds.filter((taskId) => selectedForExport.has(taskId)).length;
  const allVisibleSelected = tasks.length > 0 && visibleSelected === tasks.length;

  /** 应用搜索表单, 空字符串表示清除文本条件. */
  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onControlsChange({ ...controls, q: searchDraft.trim() });
  }

  /** 只替换一个组合筛选条件, 其余条件和状态页签保持不变. */
  function changeControl<Key extends keyof TaskQueueControls>(key: Key, value: TaskQueueControls[Key]) {
    onControlsChange({ ...controls, [key]: value });
  }

  return (
    <aside className="queue-sidebar" aria-label="审核任务队列">
      <div className="queue-head">
        <div>
          <p className="eyebrow">REVIEW QUEUE</p>
          <h2>审核任务</h2>
        </div>
        <button
          className="icon-button"
          type="button"
          onClick={onRefresh}
          disabled={loading}
          title="刷新审核队列"
          aria-label="刷新审核队列"
        >
          {loading ? "…" : "刷新"}
        </button>
      </div>

      <button className="primary-button new-task-button" type="button" onClick={onNewTask}>
        <span aria-hidden="true">＋</span> 新建审核任务
      </button>
      <button className="secondary-button new-task-button" type="button" onClick={onBatchImport}>
        批量导入商品资料
      </button>

      <form className="queue-search" role="search" onSubmit={submitSearch}>
        <input
          value={searchDraft}
          onChange={(event) => setSearchDraft(event.target.value)}
          disabled={loading}
          maxLength={200}
          placeholder="搜索 SKU 或商品名称"
          aria-label="搜索 SKU 或商品名称"
        />
        <button className="secondary-button" type="submit" disabled={loading || !searchDraft.trim()}>
          搜索
        </button>
      </form>

      <div className="filter-tabs" role="tablist" aria-label="按审核状态筛选">
        {FILTERS.map((item) => (
          <button
            key={item.value}
            type="button"
            role="tab"
            aria-selected={filter === item.value}
            className={filter === item.value ? "filter-tab active" : "filter-tab"}
            onClick={() => onFilterChange(item.value)}
          >
            {item.label}
          </button>
        ))}
      </div>

      <div className="queue-advanced-filters" aria-label="审核队列高级筛选">
        <label>
          <span>资料真实来源</span>
          <select
            value={controls.dataSource}
            onChange={(event) => changeControl("dataSource", event.target.value as ListingDataSource | "")}
            disabled={loading}
          >
            <option value="">全部来源</option>
            <option value="real_trial">{DATA_SOURCE_LABELS.real_trial}</option>
            <option value="constructed_sample">{DATA_SOURCE_LABELS.constructed_sample}</option>
            <option value="test">{DATA_SOURCE_LABELS.test}</option>
            <option value="legacy_unclassified">{DATA_SOURCE_LABELS.legacy_unclassified}</option>
          </select>
        </label>
        <label>
          <span>负责人</span>
          <select value={controls.assignment} onChange={(event) => changeControl("assignment", event.target.value as TaskQueueControls["assignment"])} disabled={loading}>
            <option value="any">全部负责人</option>
            <option value="mine">我的待办</option>
            <option value="unassigned">未分配</option>
          </select>
        </label>
        <div className="queue-filter-row">
          <label>
            <span>风险文案</span>
            <select value={controls.risk} onChange={(event) => changeControl("risk", event.target.value as BooleanFilter)} disabled={loading}>
              <option value="any">不限</option>
              <option value="yes">有风险</option>
              <option value="no">无风险</option>
            </select>
          </label>
          <label>
            <span>缺失字段</span>
            <select value={controls.missing} onChange={(event) => changeControl("missing", event.target.value as BooleanFilter)} disabled={loading}>
              <option value="any">不限</option>
              <option value="yes">有缺失</option>
              <option value="no">无缺失</option>
            </select>
          </label>
        </div>
        <div className="queue-filter-row">
          <label>
            <span>优先级</span>
            <select
              value={controls.priority}
              onChange={(event) => changeControl("priority", event.target.value as ListingTaskPriority | "")}
              disabled={loading}
            >
              <option value="">全部优先级</option>
              {(Object.keys(PRIORITY_LABELS) as ListingTaskPriority[]).map((priority) => (
                <option key={priority} value={priority}>{PRIORITY_LABELS[priority]}</option>
              ))}
            </select>
          </label>
          <label>
            <span>截止状态</span>
            <select
              value={controls.overdue}
              onChange={(event) => changeControl("overdue", event.target.value as TaskQueueControls["overdue"])}
              disabled={loading}
            >
              <option value="any">不限逾期</option>
              <option value="overdue">仅看逾期</option>
              <option value="not_overdue">仅看未逾期</option>
            </select>
          </label>
        </div>
        <label>
          <span>排序方式</span>
          <select value={controls.sort} onChange={(event) => changeControl("sort", event.target.value as ListingTaskSort)} disabled={loading}>
            <option value="updated_desc">最近更新优先</option>
            <option value="updated_asc">最早更新优先</option>
            <option value="risk_desc">风险数量最多</option>
            <option value="missing_desc">缺失字段最多</option>
            <option value="due_asc">截止时间最近优先</option>
            <option value="priority_desc">优先级从高到低</option>
          </select>
        </label>
      </div>

      <SavedViewsPanel
        views={savedViews}
        activeViewId={activeSavedViewId}
        loadWarning={savedViewsWarning}
        disabled={loading}
        onSave={onSaveView}
        onApply={onApplyView}
        onRename={onRenameView}
        onDelete={onDeleteView}
      />

      <div className="queue-result-summary" role="status">
        <span>共 {total} 个匹配任务</span>
        <button
          className="text-button"
          type="button"
          onClick={() => onControlsChange(EMPTY_QUEUE_CONTROLS)}
          disabled={loading || !advancedActive}
        >
          清空条件
        </button>
      </div>

      {exportSelectable ? (
        <div className="batch-export-bar" aria-label="已批准定稿批量交接">
          <div>
            <strong>已选 {selectedForExport.size} 个定稿</strong>
            <button
              className="text-button"
              type="button"
              onClick={() => onSelectPageForExport(pageIds, !allVisibleSelected)}
              disabled={loading || exporting || tasks.length === 0}
            >
              {allVisibleSelected ? "取消本页" : "选择本页"}
            </button>
          </div>
          <div className="batch-export-actions">
            <button className="secondary-button" type="button" onClick={() => onBatchExport("csv")} disabled={selectedForExport.size === 0 || exporting}>
              {exporting ? "生成中…" : "批量 CSV"}
            </button>
            <button className="secondary-button" type="button" onClick={() => onBatchExport("json")} disabled={selectedForExport.size === 0 || exporting}>
              批量 JSON
            </button>
          </div>
          {exportError ? <div className="action-error" role="alert">{exportError}</div> : null}
        </div>
      ) : null}

      <div className="queue-list" aria-live="polite">
        {error ? (
          <div className="inline-error">
            <p>{error}</p>
            <button className="text-button" type="button" onClick={onRefresh}>
              重新加载
            </button>
          </div>
        ) : null}
        {!error && loading && tasks.length === 0 ? (
          <div className="queue-placeholder">正在读取审核任务…</div>
        ) : null}
        {!error && !loading && tasks.length === 0 ? (
          <div className="queue-placeholder">
            <strong>{advancedActive ? "没有符合当前条件的任务" : "这里暂时没有任务"}</strong>
            <span>{advancedActive ? "调整条件、清空高级筛选，或切换状态页签。" : "可以新建一条审核任务。"}</span>
          </div>
        ) : null}
        {tasks.map((task) => {
          const isSelected = task.id === selectedId;
          return (
            <div className={`task-card-shell${exportSelectable ? " selectable" : ""}`} key={task.id}>
              {exportSelectable ? (
                <label className="task-export-check" title="选择用于批量交接">
                  <input
                    type="checkbox"
                    aria-label={`选择批量导出 ${task.id.slice(0, 8)}`}
                    checked={selectedForExport.has(task.id)}
                    onChange={() => onToggleExport(task.id)}
                    disabled={exporting}
                  />
                </label>
              ) : null}
              <button
                type="button"
                className={isSelected ? "task-card selected" : "task-card"}
                aria-current={isSelected ? "true" : undefined}
                onClick={() => onSelect(task.id)}
              >
              <div className="task-card-top">
                <span className="sku-chip">{task.sku}</span>
                <StatusBadge status={task.status} />
              </div>
              <strong className="task-card-title">{task.product_name}</strong>
              <div className="task-card-plan">
                <TaskPlanBadges
                  priority={task.priority}
                  dueAt={task.due_at}
                  isOverdue={task.is_overdue}
                  status={task.status}
                />
              </div>
              <div className="task-card-meta">
                <span>版本 v{task.current_version}</span>
                <span>{formatDateTime(task.updated_at)}</span>
              </div>
              <span className={`source-chip source-${task.data_source}`}>
                {DATA_SOURCE_LABELS[task.data_source]}
                {task.trial_cohort ? ` · ${task.trial_cohort}` : ""}
              </span>
              <span className={task.assigned_reviewer_id === currentUserId ? "assignment-chip mine" : "assignment-chip"}>
                {task.assigned_reviewer_id === currentUserId ? "我的任务" : task.assigned_reviewer_name ? `负责人：${task.assigned_reviewer_name}` : "未分配负责人"}
              </span>
              <div className="task-card-counts">
                <span className={task.missing_fields.length > 0 ? "count-chip warn" : "count-chip ok"}>
                  缺失 {task.missing_fields.length}
                </span>
                <span className={task.risk_finding_count > 0 ? "count-chip danger" : "count-chip ok"}>
                  风险 {task.risk_finding_count}
                </span>
              </div>
              </button>
            </div>
          );
        })}
      </div>

      <div className="queue-pagination" aria-label="审核队列分页">
        <button
          className="secondary-button"
          type="button"
          onClick={() => onPageChange(page - 1)}
          disabled={loading || page <= 0}
        >
          上一页
        </button>
        <span>第 {displayedPage} / {totalPages} 页</span>
        <button
          className="secondary-button"
          type="button"
          onClick={() => onPageChange(page + 1)}
          disabled={loading || page + 1 >= totalPages}
        >
          下一页
        </button>
      </div>
    </aside>
  );
}
