"""审核效率与质量指标 HTTP 接口."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from sellerflow.auth.access import AccessControl
from sellerflow.auth.models import Permission, User
from sellerflow.listing.metrics import (
    ReviewMetricsScope,
    ReviewMetricsSummary,
    calculate_review_metrics,
)
from sellerflow.listing.task_store import ReviewTaskStore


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

    return router
