// 任务状态徽标: 在队列卡片和详情页复用同一套颜色和中文名称.
import { statusLabel } from "../format";
import type { TaskStatus } from "../types";

interface StatusBadgeProps {
  /** 后端返回的稳定状态值. */
  status: TaskStatus;
}

/** 显示带颜色区分的中文审核状态. */
export default function StatusBadge({ status }: StatusBadgeProps) {
  return <span className={`status-badge status-${status}`}>{statusLabel(status)}</span>;
}
