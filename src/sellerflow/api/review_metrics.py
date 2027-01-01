"""审核效率与质量指标 HTTP 接口."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import ValidationError

from sellerflow.auth.access import AccessControl
from sellerflow.auth.models import Permission, User
from sellerflow.listing.errors import ReviewQualityTrendExportTooLargeError
from sellerflow.listing.metrics import (
    MAX_REVIEW_TREND_LIMIT,
    MAX_REVIEW_TREND_OFFSET,
    ReviewMetricsScope,
    ReviewMetricsSummary,
    ReviewQualityBucket,
    ReviewQualityTrendQuery,
    ReviewQualityTrendRange,
    ReviewQualityTrendResponse,
    calculate_review_metrics,
    calculate_review_quality_trend_export,
    calculate_review_quality_trends,
)
from sellerflow.listing.metrics_export import build_review_quality_trend_csv
from sellerflow.listing.task_store import ReviewTaskStore

_SCOPE_VALUES: dict[str, ReviewMetricsScope] = {
    "real_trial": "real_trial",
    "internal": "internal",
    "all": "all",
}
_BUCKET_VALUES: dict[str, ReviewQualityBucket] = {
    "day": "day",
    "week": "week",
}


def create_review_metrics_router(store: ReviewTaskStore, access: AccessControl) -> APIRouter:
    """创建只读审核指标路由, 与审核工作台共享任务读取权限."""
    router = APIRouter(prefix="/api/v1/review-metrics", tags=["review-metrics"])

    @router.get("/summary", response_model=ReviewMetricsSummary, summary="查看审核效率与质量指标")
    def summary(
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
        scope: Annotated[
            ReviewMetricsScope,
            Query(description="real_trial 只计真实试用, internal 计内部样例/测试, all 返回全部"),
        ] = "real_trial",
    ) -> ReviewMetricsSummary:
        """按明确来源范围计算指标; 默认严格只统计真实试用任务."""
        del user
        rows, edits, issue_feedback, missed_issues = store.get_review_metric_rows()
        return calculate_review_metrics(rows, edits, issue_feedback, missed_issues, scope=scope)

    @router.get(
        "/trends",
        response_model=ReviewQualityTrendResponse,
        summary="查看审核质量时间趋势",
    )
    def trends(
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
        query: Annotated[ReviewQualityTrendQuery, Depends(_trend_query)],
    ) -> ReviewQualityTrendResponse:
        """按 UTC 日桶或周桶返回分页趋势, 所有事件先按任务来源严格过滤."""
        del user
        rows, edits, issue_feedback, missed_issues, dispositions = (
            store.get_review_quality_trend_rows()
        )
        return calculate_review_quality_trends(
            rows,
            edits,
            issue_feedback,
            missed_issues,
            dispositions,
            range_start=query.range_start,
            range_end=query.range_end,
            scope=query.scope,
            bucket=query.bucket,
            limit=query.limit,
            offset=query.offset,
        )

    @router.get("/trends/export", summary="导出审核质量趋势 CSV")
    def export_trends(
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
        query: Annotated[ReviewQualityTrendRange, Depends(_trend_export_query)],
    ) -> Response:
        """导出完整范围的 UTF-8 BOM CSV; 超过桶数上限时拒绝而不静默截断."""
        del user
        rows, edits, issue_feedback, missed_issues, dispositions = (
            store.get_review_quality_trend_rows()
        )
        try:
            result = calculate_review_quality_trend_export(
                rows,
                edits,
                issue_feedback,
                missed_issues,
                dispositions,
                range_start=query.range_start,
                range_end=query.range_end,
                scope=query.scope,
                bucket=query.bucket,
            )
        except ReviewQualityTrendExportTooLargeError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        content = build_review_quality_trend_csv(result)
        stamp = result.generated_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        filename = f"sellerflow-review-quality-trends-{stamp}.csv"
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    return router


def _trend_query(
    scope: Annotated[
        str,
        Query(description="real_trial 只计真实试用, internal 计内部样例/测试, all 返回全部"),
    ] = "real_trial",
    range_from: Annotated[
        str | None,
        Query(alias="from", description="开始时间, 含边界; ISO 8601, 无时区按 UTC"),
    ] = None,
    range_to: Annotated[
        str | None,
        Query(alias="to", description="结束时间, 不含边界; ISO 8601, 无时区按 UTC"),
    ] = None,
    bucket: Annotated[
        str,
        Query(description="day 为 UTC 日桶, week 为周一 00:00 UTC 起始的周桶"),
    ] = "day",
    limit: Annotated[str | None, Query(description="分页大小, 1 至 100, 默认 30")] = None,
    offset: Annotated[
        str | None,
        Query(description="桶序列偏移量, 0 至 10000, 默认 0"),
    ] = None,
) -> ReviewQualityTrendQuery:
    """校验趋势查询参数并把格式、范围与分页错误统一为中文 422."""
    try:
        trend_range = _validated_trend_range(
            scope=scope,
            bucket=bucket,
            range_from=range_from,
            range_to=range_to,
        )
        parsed_limit = _bounded_integer(
            limit,
            name="limit",
            default=30,
            minimum=1,
            maximum=MAX_REVIEW_TREND_LIMIT,
        )
        parsed_offset = _bounded_integer(
            offset,
            name="offset",
            default=0,
            minimum=0,
            maximum=MAX_REVIEW_TREND_OFFSET,
        )
        return ReviewQualityTrendQuery(
            scope=trend_range.scope,
            bucket=trend_range.bucket,
            range_start=trend_range.range_start,
            range_end=trend_range.range_end,
            limit=parsed_limit,
            offset=parsed_offset,
        )
    except (ValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"趋势查询条件无效: {_query_error_message(exc)}",
        ) from exc


def _trend_export_query(
    scope: Annotated[
        str,
        Query(description="real_trial 只计真实试用, internal 计内部样例/测试, all 返回全部"),
    ] = "real_trial",
    range_from: Annotated[
        str | None,
        Query(alias="from", description="开始时间, 含边界; ISO 8601, 无时区按 UTC"),
    ] = None,
    range_to: Annotated[
        str | None,
        Query(alias="to", description="结束时间, 不含边界; ISO 8601, 无时区按 UTC"),
    ] = None,
    bucket: Annotated[
        str,
        Query(description="day 为 UTC 日桶, week 为周一 00:00 UTC 起始的周桶"),
    ] = "day",
) -> ReviewQualityTrendRange:
    """校验导出范围; 分页参数不适用于导出, 完整桶数由业务层再次限制."""
    try:
        return _validated_trend_range(
            scope=scope,
            bucket=bucket,
            range_from=range_from,
            range_to=range_to,
        )
    except (ValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"趋势查询条件无效: {_query_error_message(exc)}",
        ) from exc


def _validated_trend_range(
    *,
    scope: str,
    bucket: str,
    range_from: str | None,
    range_to: str | None,
) -> ReviewQualityTrendRange:
    """解析来源、UTC 时间和分桶粒度, 生成共享的严格范围模型."""
    normalized_scope = _SCOPE_VALUES.get(scope)
    if normalized_scope is None:
        raise ValueError("scope 只能是 real_trial、internal 或 all")
    normalized_bucket = _BUCKET_VALUES.get(bucket)
    if normalized_bucket is None:
        raise ValueError("bucket 只能是 day 或 week")
    start = _query_datetime(range_from, name="from")
    end = _query_datetime(range_to, name="to")
    return ReviewQualityTrendRange(
        scope=normalized_scope,
        bucket=normalized_bucket,
        range_start=start,
        range_end=end,
    )


def _query_datetime(value: str | None, *, name: str) -> datetime:
    """解析必填 ISO 8601 时间并把无时区值按 UTC 解释."""
    if value is None or not value.strip():
        raise ValueError(f"缺少 {name} 参数")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{name} 必须为有效的 ISO 8601 日期时间") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _bounded_integer(
    value: str | None,
    *,
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    """解析十进制整数并拒绝越界分页, 保持错误响应中文且稳定."""
    if value is None:
        return default
    try:
        parsed = int(value, 10)
    except ValueError as exc:
        raise ValueError(f"{name} 必须为整数") from exc
    if parsed < minimum or parsed > maximum:
        raise ValueError(f"{name} 必须在 {minimum} 至 {maximum} 之间")
    return parsed


def _query_error_message(exc: ValidationError | ValueError) -> str:
    """提取首个校验错误并去掉 Pydantic 英文前缀, 保证 detail 简洁可读."""
    if isinstance(exc, ValidationError):
        message = str(exc.errors()[0].get("msg", "查询条件格式无效"))
        return message.removeprefix("Value error, ")
    return str(exc)
