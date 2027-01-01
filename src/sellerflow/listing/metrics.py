"""按任务来源计算审核效率、质量指标与 UTC 时间桶趋势."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from statistics import fmean
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sellerflow.listing.errors import ReviewQualityTrendExportTooLargeError

ReviewMetricsScope = Literal["real_trial", "internal", "all"]
ReviewQualityBucket = Literal["day", "week"]
ReviewQualitySampleStatus = Literal["has_samples", "no_samples"]

MAX_REVIEW_TREND_RANGE_DAYS = 730
MAX_REVIEW_TREND_LIMIT = 100
MAX_REVIEW_TREND_OFFSET = 10_000
MAX_REVIEW_TREND_EXPORT_BUCKETS = 366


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


class ReviewQualityTrendRange(BaseModel):
    """趋势查询的共享范围条件; 首尾时间转换为 UTC, 并按半开区间处理."""

    model_config = ConfigDict(extra="forbid")

    scope: ReviewMetricsScope = "real_trial"
    bucket: ReviewQualityBucket = "day"
    range_start: datetime
    range_end: datetime

    @field_validator("range_start", "range_end")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        """把无时区时间按 UTC 解释, 有偏移的时间统一转换到 UTC."""
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_range(self) -> "ReviewQualityTrendRange":
        """拒绝空区间和超长区间, 防止无界扫描或含糊的首尾边界."""
        if self.range_start >= self.range_end:
            raise ValueError("开始时间必须早于结束时间")
        if self.range_end - self.range_start > timedelta(days=MAX_REVIEW_TREND_RANGE_DAYS):
            raise ValueError(f"查询时间范围不能超过 {MAX_REVIEW_TREND_RANGE_DAYS} 天")
        return self


class ReviewQualityTrendQuery(ReviewQualityTrendRange):
    """趋势 HTTP 查询条件; 分页仅作用于桶序列, 不改变指标计算范围."""

    limit: int = Field(default=30, ge=1, le=MAX_REVIEW_TREND_LIMIT)
    offset: int = Field(default=0, ge=0, le=MAX_REVIEW_TREND_OFFSET)


class ReviewQualityTrendBucket(BaseModel):
    """单个 UTC 日桶或周桶的审核质量聚合, 不含任务原文和反馈理由."""

    bucket_start: datetime
    bucket_end: datetime
    has_samples: bool
    sample_status: ReviewQualitySampleStatus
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
    # 没有明确分类反馈时, 误报率必须保持 null, 不能伪造为看似完美的 0%.
    issue_classifications: int
    confirmed_issues: int
    false_positive_issues: int
    false_positive_rate: float | None
    missed_issue_reports: int
    tasks_with_missed_issues: int
    rule_feedback_dispositions: int
    accepted_rule_feedback: int
    rejected_rule_feedback: int


class ReviewQualityTrendResponse(BaseModel):
    """带范围与分页元数据审核质量趋势, 不输出趋势改善等推断结论."""

    generated_at: datetime
    scope: ReviewMetricsScope
    bucket: ReviewQualityBucket
    range_start: datetime
    range_end: datetime
    total_buckets: int
    limit: int
    offset: int
    has_samples: bool
    sample_status: ReviewQualitySampleStatus
    items: list[ReviewQualityTrendBucket]


@dataclass
class _TrendBucketAccumulator:
    """聚合单个时间桶所需的原始计数容器, 不保留任务或反馈文本."""

    statuses: list[str] = field(default_factory=list[str])
    cycle_durations: list[float] = field(default_factory=list[float])
    human_versions: int = 0
    human_edited_tasks: int = 0
    tasks_with_risk_findings: int = 0
    tasks_with_missing_fields: int = 0
    changed_field_counts: list[int] = field(default_factory=list[int])
    confirmed_issues: int = 0
    false_positive_issues: int = 0
    missed_issue_reports: int = 0
    missed_task_ids: set[str] = field(default_factory=set[str])
    accepted_dispositions: int = 0
    rejected_dispositions: int = 0

    @property
    def has_samples(self) -> bool:
        """只要桶内存在任务或有效事件就视为有样本, 空桶不推断任何趋势."""
        return bool(
            self.statuses
            or self.changed_field_counts
            or self.confirmed_issues
            or self.false_positive_issues
            or self.missed_issue_reports
            or self.accepted_dispositions
            or self.rejected_dispositions
        )


def _source_included(source: str, scope: ReviewMetricsScope) -> bool:
    """按统一来源口径判断任务是否进入指标, 内部范围排除历史未分类数据."""
    if scope == "all":
        return True
    if scope == "real_trial":
        return source == "real_trial"
    return source in {"constructed_sample", "test"}


def _review_flags(row: Mapping[str, object]) -> tuple[bool, bool]:
    """从当前版本检查报告提取风险与缺失标记, 损坏 JSON 按无发现处理."""
    try:
        review = json.loads(str(row["review_json"]))
    except (json.JSONDecodeError, TypeError):
        review = {}
    if not isinstance(review, dict):
        return False, False
    parsed_review = cast(dict[str, object], review)
    findings = parsed_review.get("risk_findings")
    missing = parsed_review.get("missing_fields")
    has_risk = isinstance(findings, list) and bool(cast(list[object], findings))
    has_missing = isinstance(missing, list) and bool(cast(list[object], missing))
    return has_risk, has_missing


def _changed_field_count(edit: Mapping[str, object]) -> int | None:
    """读取一次人工编辑的改动字段数, 旧记录格式异常时不伪造为一次编辑."""
    try:
        parsed = json.loads(str(edit["details_json"]))
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    parsed_edit = cast(dict[str, object], parsed)
    fields = parsed_edit.get("changed_fields")
    if not isinstance(fields, list):
        return None
    return len(cast(list[object], fields))


def _parse_utc_datetime(value: object) -> datetime:
    """解析数据库 ISO 时间并统一为 UTC, 兼容旧记录缺少时区的情况."""
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _aligned_bucket_start(value: datetime, bucket: ReviewQualityBucket) -> datetime:
    """向下对齐到 UTC 日界或周一 00:00 UTC, 作为完整时间桶起点."""
    utc_value = value.astimezone(UTC)
    day_start = utc_value.replace(hour=0, minute=0, second=0, microsecond=0)
    if bucket == "day":
        return day_start
    return day_start - timedelta(days=day_start.weekday())


def _bucket_step(bucket: ReviewQualityBucket) -> timedelta:
    """返回日桶或周桶的固定步长."""
    return timedelta(days=1 if bucket == "day" else 7)


def _bucket_index(
    timestamp: datetime,
    range_start: datetime,
    range_end: datetime,
    first_bucket_start: datetime,
    step: timedelta,
) -> int | None:
    """把事件映射到半开查询区间内的桶索引, 区间外事件不参加统计."""
    if timestamp < range_start or timestamp >= range_end:
        return None
    return (timestamp - first_bucket_start) // step


def _trend_bucket_starts(
    range_start: datetime,
    range_end: datetime,
    bucket: ReviewQualityBucket,
) -> tuple[datetime, timedelta, list[datetime]]:
    """生成覆盖查询区间且按 UTC 对齐的完整桶起点序列."""
    first_bucket = _aligned_bucket_start(range_start, bucket)
    step = _bucket_step(bucket)
    starts: list[datetime] = []
    cursor = first_bucket
    while cursor < range_end:
        starts.append(cursor)
        cursor += step
    return first_bucket, step, starts


def _build_trend_items(
    rows: Sequence[Mapping[str, object]],
    edit_details: Sequence[Mapping[str, object]],
    issue_feedback_rows: Sequence[Mapping[str, object]],
    missed_issue_rows: Sequence[Mapping[str, object]],
    disposition_rows: Sequence[Mapping[str, object]],
    *,
    query: ReviewQualityTrendRange,
) -> list[ReviewQualityTrendBucket]:
    """按状态、编辑、反馈、漏报和最新处置的约定时间聚合每个趋势桶."""
    # 来源映射覆盖区间外创建的任务, 这样查询区间内发生的旧任务反馈仍能正确归属来源.
    scoped_tasks: dict[str, Mapping[str, object]] = {}
    for row in rows:
        task_id = str(row["id"])
        if _source_included(str(row["data_source"]), query.scope):
            scoped_tasks[task_id] = row

    first_bucket, step, bucket_starts = _trend_bucket_starts(
        query.range_start, query.range_end, query.bucket
    )
    accumulators = [_TrendBucketAccumulator() for _ in bucket_starts]

    for row in scoped_tasks.values():
        created_at = _parse_utc_datetime(row["created_at"])
        index = _bucket_index(created_at, query.range_start, query.range_end, first_bucket, step)
        if index is None:
            continue
        accumulator = accumulators[index]
        accumulator.statuses.append(str(row["status"]))
        versions = int(str(row["human_versions"]))
        accumulator.human_versions += versions
        if versions > 0:
            accumulator.human_edited_tasks += 1
        reviewed_at = row["reviewed_at"]
        if reviewed_at:
            accumulator.cycle_durations.append(
                (_parse_utc_datetime(reviewed_at) - created_at).total_seconds()
            )
        has_risk, has_missing = _review_flags(row)
        if has_risk:
            accumulator.tasks_with_risk_findings += 1
        if has_missing:
            accumulator.tasks_with_missing_fields += 1

    for edit in edit_details:
        task_id = str(edit.get("task_id", ""))
        if task_id not in scoped_tasks:
            continue
        occurred_at = _parse_utc_datetime(edit["occurred_at"])
        index = _bucket_index(occurred_at, query.range_start, query.range_end, first_bucket, step)
        if index is None:
            continue
        changed_count = _changed_field_count(edit)
        if changed_count is not None:
            accumulators[index].changed_field_counts.append(changed_count)

    for feedback in issue_feedback_rows:
        task_id = str(feedback.get("task_id", ""))
        if task_id not in scoped_tasks:
            continue
        recorded_at = _parse_utc_datetime(feedback["recorded_at"])
        index = _bucket_index(recorded_at, query.range_start, query.range_end, first_bucket, step)
        if index is None:
            continue
        classification = str(feedback["classification"])
        if classification == "confirmed":
            accumulators[index].confirmed_issues += 1
        elif classification == "false_positive":
            accumulators[index].false_positive_issues += 1

    for missed in missed_issue_rows:
        task_id = str(missed.get("task_id", ""))
        if task_id not in scoped_tasks:
            continue
        reported_at = _parse_utc_datetime(missed["reported_at"])
        index = _bucket_index(reported_at, query.range_start, query.range_end, first_bucket, step)
        if index is None:
            continue
        accumulator = accumulators[index]
        accumulator.missed_issue_reports += 1
        accumulator.missed_task_ids.add(task_id)

    for disposition in disposition_rows:
        task_id = str(disposition.get("task_id", ""))
        if task_id not in scoped_tasks:
            continue
        recorded_at = _parse_utc_datetime(disposition["recorded_at"])
        index = _bucket_index(recorded_at, query.range_start, query.range_end, first_bucket, step)
        if index is None:
            continue
        decision = str(disposition["decision"])
        if decision == "accepted":
            accumulators[index].accepted_dispositions += 1
        elif decision == "rejected":
            accumulators[index].rejected_dispositions += 1

    items: list[ReviewQualityTrendBucket] = []
    for bucket_start, accumulator in zip(bucket_starts, accumulators, strict=True):
        total = len(accumulator.statuses)
        approved = accumulator.statuses.count("approved")
        returned = accumulator.statuses.count("returned")
        classifications = accumulator.confirmed_issues + accumulator.false_positive_issues
        has_samples = accumulator.has_samples
        items.append(
            ReviewQualityTrendBucket(
                bucket_start=bucket_start,
                bucket_end=bucket_start + step,
                has_samples=has_samples,
                sample_status="has_samples" if has_samples else "no_samples",
                total_tasks=total,
                pending_tasks=accumulator.statuses.count("needs_review"),
                approved_tasks=approved,
                returned_tasks=returned,
                closed_tasks=approved + returned,
                average_cycle_seconds=(
                    round(fmean(accumulator.cycle_durations), 2)
                    if accumulator.cycle_durations
                    else None
                ),
                human_edited_tasks=accumulator.human_edited_tasks,
                human_edited_task_rate=(accumulator.human_edited_tasks / total if total else 0.0),
                human_versions=accumulator.human_versions,
                average_human_saves_per_task=(accumulator.human_versions / total if total else 0.0),
                draft_edit_events=len(accumulator.changed_field_counts),
                average_changed_fields_per_edit=(
                    fmean(accumulator.changed_field_counts)
                    if accumulator.changed_field_counts
                    else None
                ),
                tasks_with_risk_findings=accumulator.tasks_with_risk_findings,
                tasks_with_missing_fields=accumulator.tasks_with_missing_fields,
                issue_classifications=classifications,
                confirmed_issues=accumulator.confirmed_issues,
                false_positive_issues=accumulator.false_positive_issues,
                false_positive_rate=(
                    accumulator.false_positive_issues / classifications if classifications else None
                ),
                missed_issue_reports=accumulator.missed_issue_reports,
                tasks_with_missed_issues=len(accumulator.missed_task_ids),
                rule_feedback_dispositions=(
                    accumulator.accepted_dispositions + accumulator.rejected_dispositions
                ),
                accepted_rule_feedback=accumulator.accepted_dispositions,
                rejected_rule_feedback=accumulator.rejected_dispositions,
            )
        )
    return items


def _build_trend_response(
    items: list[ReviewQualityTrendBucket],
    query: ReviewQualityTrendRange,
    *,
    limit: int,
    offset: int,
    generated_at: datetime | None,
) -> ReviewQualityTrendResponse:
    """组装趋势响应并仅对桶序列分页, 总体样本标记始终基于完整查询范围."""
    timestamp = generated_at or datetime.now(UTC)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    else:
        timestamp = timestamp.astimezone(UTC)
    has_samples = any(item.has_samples for item in items)
    return ReviewQualityTrendResponse(
        generated_at=timestamp,
        scope=query.scope,
        bucket=query.bucket,
        range_start=query.range_start,
        range_end=query.range_end,
        total_buckets=len(items),
        limit=limit,
        offset=offset,
        has_samples=has_samples,
        sample_status="has_samples" if has_samples else "no_samples",
        items=items[offset : offset + limit],
    )


def calculate_review_quality_trends(
    rows: Sequence[Mapping[str, object]],
    edit_details: Sequence[Mapping[str, object]],
    issue_feedback_rows: Sequence[Mapping[str, object]] = (),
    missed_issue_rows: Sequence[Mapping[str, object]] = (),
    disposition_rows: Sequence[Mapping[str, object]] = (),
    *,
    range_start: datetime,
    range_end: datetime,
    scope: ReviewMetricsScope = "real_trial",
    bucket: ReviewQualityBucket = "day",
    limit: int = 30,
    offset: int = 0,
    generated_at: datetime | None = None,
) -> ReviewQualityTrendResponse:
    """校验范围与分页后计算分页趋势, 保留每个无样本桶的显式空语义."""
    query = ReviewQualityTrendQuery(
        scope=scope,
        bucket=bucket,
        range_start=range_start,
        range_end=range_end,
        limit=limit,
        offset=offset,
    )
    items = _build_trend_items(
        rows,
        edit_details,
        issue_feedback_rows,
        missed_issue_rows,
        disposition_rows,
        query=query,
    )
    return _build_trend_response(
        items,
        query,
        limit=query.limit,
        offset=query.offset,
        generated_at=generated_at,
    )


def calculate_review_quality_trend_export(
    rows: Sequence[Mapping[str, object]],
    edit_details: Sequence[Mapping[str, object]],
    issue_feedback_rows: Sequence[Mapping[str, object]] = (),
    missed_issue_rows: Sequence[Mapping[str, object]] = (),
    disposition_rows: Sequence[Mapping[str, object]] = (),
    *,
    range_start: datetime,
    range_end: datetime,
    scope: ReviewMetricsScope = "real_trial",
    bucket: ReviewQualityBucket = "day",
    generated_at: datetime | None = None,
) -> ReviewQualityTrendResponse:
    """生成不截断的完整趋势; 超过安全桶数时整体拒绝导出."""
    query = ReviewQualityTrendRange(
        scope=scope,
        bucket=bucket,
        range_start=range_start,
        range_end=range_end,
    )
    items = _build_trend_items(
        rows,
        edit_details,
        issue_feedback_rows,
        missed_issue_rows,
        disposition_rows,
        query=query,
    )
    if len(items) > MAX_REVIEW_TREND_EXPORT_BUCKETS:
        raise ReviewQualityTrendExportTooLargeError(
            f"当前范围包含 {len(items)} 个趋势桶, 单次最多导出 "
            f"{MAX_REVIEW_TREND_EXPORT_BUCKETS} 个, 请缩小时间范围"
        )
    return _build_trend_response(
        items,
        query,
        limit=len(items),
        offset=0,
        generated_at=generated_at,
    )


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

    scoped_rows = [row for row in rows if _source_included(str(row["data_source"]), scope)]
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
        has_risk, has_missing = _review_flags(row)
        if has_risk:
            risk_tasks += 1
        if has_missing:
            missing_tasks += 1

    changed_counts: list[int] = []
    for edit in edit_details:
        if str(edit.get("task_id", "")) not in scoped_ids:
            continue
        changed_count = _changed_field_count(edit)
        if changed_count is not None:
            changed_counts.append(changed_count)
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
