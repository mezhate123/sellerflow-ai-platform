"""审核效率与质量指标计算; 统计已保存任务、版本和明确反馈, 当前不区分任务来源."""

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from statistics import fmean
from typing import cast

from pydantic import BaseModel


class ReviewMetricsSummary(BaseModel):
    """M1 运营试用的可观察指标, 明确区分人工编辑率与无法自动判断的大幅修改."""

    generated_at: datetime
    total_tasks: int
    pending_tasks: int
    approved_tasks: int
    returned_tasks: int
    closed_tasks: int
    average_cycle_seconds: float | None
    human_edited_tasks: int
    human_edited_task_rate: float
    human_versions: int
    average_human_saves_per_task: float
    draft_edit_events: int
    average_changed_fields_per_edit: float | None
    tasks_with_risk_findings: int
    tasks_with_missing_fields: int
    # 以下字段只统计审核人明确提交的样本; 未反馈的问题不能自动当作有效或误报.
    issue_classifications: int
    confirmed_issues: int
    false_positive_issues: int
    false_positive_rate: float | None
    missed_issue_reports: int
    tasks_with_missed_issues: int


def calculate_review_metrics(
    rows: Sequence[Mapping[str, object]],
    edit_details: Sequence[str],
    issue_feedback_rows: Sequence[Mapping[str, object]] = (),
    missed_issue_rows: Sequence[Mapping[str, object]] = (),
) -> ReviewMetricsSummary:
    """根据已保存任务、编辑事件和审核反馈计算汇总指标, 不推断业务价值."""
    now = datetime.now(UTC)
    total = len(rows)
    statuses = [str(row["status"]) for row in rows]
    approved = statuses.count("approved")
    returned = statuses.count("returned")
    durations: list[float] = []
    human_versions = 0
    edited_tasks = 0
    risk_tasks = 0
    missing_tasks = 0
    for row in rows:
        versions = int(str(row["human_versions"]))
        human_versions += versions
        if versions > 0:
            edited_tasks += 1
        created_at = datetime.fromisoformat(str(row["created_at"]))
        reviewed_at = row["reviewed_at"]
        if reviewed_at:
            durations.append(
                (datetime.fromisoformat(str(reviewed_at)) - created_at).total_seconds()
            )
        try:
            review = json.loads(str(row["review_json"]))
        except (json.JSONDecodeError, TypeError):
            review = {}
        if isinstance(review, dict):
            parsed_review = cast(dict[str, object], review)
            findings = parsed_review.get("risk_findings")
            missing = parsed_review.get("missing_fields")
            if isinstance(findings, list) and findings:
                risk_tasks += 1
            if isinstance(missing, list) and missing:
                missing_tasks += 1

    changed_counts: list[int] = []
    for detail in edit_details:
        try:
            parsed = json.loads(detail)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(parsed, dict):
            parsed_edit = cast(dict[str, object], parsed)
            fields = parsed_edit.get("changed_fields")
            if isinstance(fields, list):
                changed_counts.append(len(cast(list[object], fields)))
    classifications = [str(row["classification"]) for row in issue_feedback_rows]
    confirmed = classifications.count("confirmed")
    false_positives = classifications.count("false_positive")
    classified = confirmed + false_positives
    missed_task_ids = {str(row["task_id"]) for row in missed_issue_rows}
    return ReviewMetricsSummary(
        generated_at=now,
        total_tasks=total,
        pending_tasks=statuses.count("needs_review"),
        approved_tasks=approved,
        returned_tasks=returned,
        closed_tasks=approved + returned,
        average_cycle_seconds=round(fmean(durations), 2) if durations else None,
        human_edited_tasks=edited_tasks,
        human_edited_task_rate=edited_tasks / total if total else 0.0,
        human_versions=human_versions,
        average_human_saves_per_task=human_versions / total if total else 0.0,
        draft_edit_events=len(changed_counts),
        average_changed_fields_per_edit=fmean(changed_counts) if changed_counts else None,
        tasks_with_risk_findings=risk_tasks,
        tasks_with_missing_fields=missing_tasks,
        issue_classifications=classified,
        confirmed_issues=confirmed,
        false_positive_issues=false_positives,
        false_positive_rate=(false_positives / classified if classified else None),
        missed_issue_reports=len(missed_issue_rows),
        tasks_with_missed_issues=len(missed_task_ids),
    )
