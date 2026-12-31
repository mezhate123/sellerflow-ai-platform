"""按任务来源计算审核效率与质量指标, 隔离真实业务试用和内部规则验证."""

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from statistics import fmean
from typing import Literal, cast

from pydantic import BaseModel

ReviewMetricsScope = Literal["real_trial", "internal", "all"]


class TaskSourceCounts(BaseModel):
    """当前数据库中各来源任务数量, 帮助调用方看清筛选前的样本组成."""

    total: int
    real_trial: int
    constructed_sample: int
    test: int
    legacy_unclassified: int


class ReviewMetricsSummary(BaseModel):
    """指定来源范围的审核指标; 默认真实试用, 不把内部样例算作业务效果."""

    generated_at: datetime
    scope: ReviewMetricsScope
    recorded_tasks_by_source: TaskSourceCounts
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
    edit_details: Sequence[Mapping[str, object]],
    issue_feedback_rows: Sequence[Mapping[str, object]] = (),
    missed_issue_rows: Sequence[Mapping[str, object]] = (),
    *,
    scope: ReviewMetricsScope = "real_trial",
) -> ReviewMetricsSummary:
    """先按任务来源过滤所有事件, 再计算指标; 不把构造样例反馈混入真实试用."""
    now = datetime.now(UTC)
    source_names = [str(row["data_source"]) for row in rows]
    recorded_counts = TaskSourceCounts(
        total=len(rows),
        real_trial=source_names.count("real_trial"),
        constructed_sample=source_names.count("constructed_sample"),
        test=source_names.count("test"),
        legacy_unclassified=source_names.count("legacy_unclassified"),
    )

    def included(source: str) -> bool:
        """按调用范围判断任务是否进入业务指标, 内部范围不含历史未分类任务."""
        if scope == "all":
            return True
        if scope == "real_trial":
            return source == "real_trial"
        return source in {"constructed_sample", "test"}

    scoped_rows = [row for row in rows if included(str(row["data_source"]))]
    scoped_ids = {str(row["id"]) for row in scoped_rows}
    total = len(scoped_rows)
    statuses = [str(row["status"]) for row in scoped_rows]
    approved = statuses.count("approved")
    returned = statuses.count("returned")
    durations: list[float] = []
    human_versions = 0
    edited_tasks = 0
    risk_tasks = 0
    missing_tasks = 0
    for row in scoped_rows:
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
    for edit in edit_details:
        if str(edit.get("task_id", "")) not in scoped_ids:
            continue
        try:
            parsed = json.loads(str(edit["details_json"]))
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(parsed, dict):
            parsed_edit = cast(dict[str, object], parsed)
            fields = parsed_edit.get("changed_fields")
            if isinstance(fields, list):
                changed_counts.append(len(cast(list[object], fields)))
    scoped_feedback = [row for row in issue_feedback_rows if str(row["task_id"]) in scoped_ids]
    classifications = [str(row["classification"]) for row in scoped_feedback]
    confirmed = classifications.count("confirmed")
    false_positives = classifications.count("false_positive")
    classified = confirmed + false_positives
    scoped_missed = [row for row in missed_issue_rows if str(row["task_id"]) in scoped_ids]
    missed_task_ids = {str(row["task_id"]) for row in scoped_missed}
    return ReviewMetricsSummary(
        generated_at=now,
        scope=scope,
        recorded_tasks_by_source=recorded_counts,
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
        missed_issue_reports=len(scoped_missed),
        tasks_with_missed_issues=len(missed_task_ids),
    )
