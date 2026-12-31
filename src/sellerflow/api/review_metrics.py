"""审核效率与质量指标 HTTP 接口."""

from typing import Annotated

from fastapi import APIRouter, Depends

from sellerflow.auth.access import AccessControl
from sellerflow.auth.models import Permission, User
from sellerflow.listing.metrics import ReviewMetricsSummary, calculate_review_metrics
from sellerflow.listing.task_store import ReviewTaskStore


def create_review_metrics_router(store: ReviewTaskStore, access: AccessControl) -> APIRouter:
    """创建只读审核指标路由, 与审核工作台共享任务读取权限."""
    router = APIRouter(prefix="/api/v1/review-metrics", tags=["review-metrics"])

    @router.get("/summary", response_model=ReviewMetricsSummary, summary="查看审核效率与质量指标")
    def summary(
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
    ) -> ReviewMetricsSummary:
        """从已保存任务、版本、事件和审核反馈计算指标; 当前未按来源过滤."""
        del user
        rows, edits, issue_feedback, missed_issues = store.get_review_metric_rows()
        return calculate_review_metrics(rows, edits, issue_feedback, missed_issues)

    return router
