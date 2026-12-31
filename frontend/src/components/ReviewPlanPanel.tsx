// 任务计划面板: 在待审核或已退回任务中设置优先级、截止时间并取消截止.
import { useEffect, useState } from "react";

import { PRIORITY_LABELS } from "../format";
import type {
  ListingTaskDetail,
  ListingTaskPriority,
  TaskPlanUpdateRequest,
} from "../types";
import TaskPlanBadges from "./TaskPlanBadges";

interface ReviewPlanPanelProps {
  /** 当前任务详情, 服务端字段是表单同步的唯一依据. */
  detail: ListingTaskDetail;
  /** 任一写操作执行时禁用计划按钮, 避免与审核动作竞争. */
  busy: boolean;
  /** 保存计划或取消截止; 成功返回 true, 失败保留输入供修正. */
  onUpdatePlan: (input: TaskPlanUpdateRequest) => Promise<boolean>;
}

/** 把 UTC ISO 时间转换为浏览器本地 datetime-local 输入值, 便于运营按本地时间编辑. */
function toLocalInputValue(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** 展示当前计划值班并允许有权限的运营调整待处理任务. */
export default function ReviewPlanPanel({ detail, busy, onUpdatePlan }: ReviewPlanPanelProps) {
  const originalDueInput = toLocalInputValue(detail.due_at);
  const [priority, setPriority] = useState<ListingTaskPriority>(detail.priority);
  const [dueInput, setDueInput] = useState(originalDueInput);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const actionable = detail.status === "needs_review" || detail.status === "returned";

  useEffect(() => {
    setPriority(detail.priority);
    setDueInput(toLocalInputValue(detail.due_at));
    setError(null);
  }, [detail.id, detail.priority, detail.due_at]);

  const changed = priority !== detail.priority || dueInput !== originalDueInput;

  /** 只提交发生变化的字段; 原生本地时间在浏览器内转换后以 UTC ISO 发给后端. */
  async function savePlan() {
    const input: TaskPlanUpdateRequest = {};
    if (priority !== detail.priority) input.priority = priority;
    if (dueInput !== originalDueInput) {
      if (!dueInput) {
        input.due_at = null;
      } else {
        const parsed = new Date(dueInput);
        if (Number.isNaN(parsed.getTime())) {
          setError("请输入有效的截止时间。");
          return;
        }
        input.due_at = parsed.toISOString();
      }
    }
    setWorking(true);
    setError(null);
    const saved = await onUpdatePlan(input);
    setWorking(false);
    if (!saved) setError("任务计划保存失败，请根据上方提示修正后重试。");
  }

  /** 显式取消已有截止时间, 不影响优先级和审核状态. */
  async function clearDue() {
    setWorking(true);
    setError(null);
    const saved = await onUpdatePlan({ due_at: null });
    setWorking(false);
    if (!saved) setError("取消截止时间失败，请稍后重试。");
  }

  return (
    <section className="review-plan-panel" aria-label="任务优先级与截止时间">
      <div className="review-plan-head">
        <div>
          <p className="eyebrow">PRIORITY & SLA</p>
          <h3>任务计划</h3>
        </div>
        <TaskPlanBadges
          priority={detail.priority}
          dueAt={detail.due_at}
          isOverdue={detail.is_overdue}
          status={detail.status}
        />
      </div>
      {actionable ? (
        <div className="review-plan-controls">
          <label>
            <span>优先级</span>
            <select
              aria-label="任务优先级"
              value={priority}
              onChange={(event) => setPriority(event.target.value as ListingTaskPriority)}
              disabled={busy || working}
            >
              {Object.entries(PRIORITY_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <label>
            <span>截止时间（浏览器本地时间）</span>
            <input
              aria-label="截止时间"
              type="datetime-local"
              value={dueInput}
              onChange={(event) => setDueInput(event.target.value)}
              disabled={busy || working}
            /></label>
          <div className="review-plan-actions">
            <button
              className="primary-button"
              type="button"
              onClick={() => void savePlan()}
              disabled={busy || working || !changed}
            >
              {working ? "正在保存…" : "保存计划"}
            </button>
            <button
              className="ghost-button"
              type="button"
              onClick={() => void clearDue()}
              disabled={busy || working || detail.due_at === null}
            >
              取消截止时间
            </button>
          </div>
          <small>优先级与截止时间不产生新草稿版本；截止时间由服务端换算为 UTC 并判断是否逾期。</small>
        </div>
      ) : (
        <p className="report-note">已批准定稿不能修改优先级和截止时间，也不再继续计算逾期 SLA。</p>
      )}
      {error ? <div className="action-error" role="alert">{error}</div> : null}
    </section>
  );
}
