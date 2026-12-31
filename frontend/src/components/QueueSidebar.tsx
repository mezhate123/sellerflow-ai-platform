// 左侧审核队列: 负责状态筛选、刷新、新建任务和选择当前任务.
import { DATA_SOURCE_LABELS, formatDateTime } from "../format";
import type { ListingTaskSummary, TaskStatus } from "../types";
import StatusBadge from "./StatusBadge";

export type TaskFilter = TaskStatus | "all";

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
  /** 切换状态筛选. */
  onFilterChange: (filter: TaskFilter) => void;
  /** 选择一条任务进入审核. */
  onSelect: (taskId: string) => void;
  /** 重新加载当前队列. */
  onRefresh: () => void;
  /** 打开新建任务窗口. */
  onNewTask: () => void;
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
  onFilterChange,
  onSelect,
  onRefresh,
  onNewTask,
}: QueueSidebarProps) {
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
            <strong>这里暂时没有任务</strong>
            <span>可以切换筛选条件，或新建一条审核任务。</span>
          </div>
        ) : null}
        {tasks.map((task) => {
          const isSelected = task.id === selectedId;
          return (
            <button
              key={task.id}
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
              <div className="task-card-meta">
                <span>版本 v{task.current_version}</span>
                <span>{formatDateTime(task.updated_at)}</span>
              </div>
              <span className={`source-chip source-${task.data_source}`}>
                {DATA_SOURCE_LABELS[task.data_source]}
                {task.trial_cohort ? ` · ${task.trial_cohort}` : ""}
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
          );
        })}
      </div>
    </aside>
  );
}
