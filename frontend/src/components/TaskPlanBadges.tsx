// 审核任务计划徽标: 在队列、任务头部和个人工作台中复用同一优先级与 SLA 文案.
import { formatDateTime, priorityLabel } from "../format";
import type { ListingTaskPriority, TaskStatus } from "../types";

interface TaskPlanBadgesProps {
  /** 任务优先级. */
  priority: ListingTaskPriority;
  /** 截止时间; 未设置时为空. */
  dueAt: string | null;
  /** 服务端计算的当前逾期状态. */
  isOverdue: boolean;
  /** 状态用于解释已批准定稿不再继续计算 SLA. */
  status?: TaskStatus;
}

/** 展示优先级, 以及由服务端结果驱动的截止或逾期状态. */
export default function TaskPlanBadges({ priority, dueAt, isOverdue, status }: TaskPlanBadgesProps) {
  const dueLabel = !dueAt
    ? "未设截止"
    : status === "approved"
      ? `定稿 · 截止 ${formatDateTime(dueAt)}`
      : isOverdue
        ? `已逾期 · ${formatDateTime(dueAt)}`
        : `截止 ${formatDateTime(dueAt)}`;

  return (
    <span className="plan-badges" aria-label="任务优先级与截止状态">
      <span className={`priority-chip priority-${priority}`}>{priorityLabel(priority)}</span>
      <span className={isOverdue ? "due-chip overdue" : dueAt ? "due-chip" : "due-chip muted"}>
        {dueLabel}
      </span>
    </span>
  );
}
