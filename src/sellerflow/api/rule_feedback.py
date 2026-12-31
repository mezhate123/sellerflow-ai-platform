"""规则反馈处置队列的认证 HTTP 接口.

读取允许具备审核读取权限的角色; 写入处置只允许具备规则写权限的管理员,
从而把运营提交反馈与决定是否进入规则评估的职责分开.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status

from sellerflow.auth.access import AccessControl, actor_for
from sellerflow.auth.models import Permission, User
from sellerflow.listing.errors import ListingTaskNotFoundError
from sellerflow.listing.rule_feedback_models import (
    RuleFeedbackDispositionRequest,
    RuleFeedbackItem,
    RuleFeedbackKind,
    RuleFeedbackListResponse,
)
from sellerflow.listing.task_store import ReviewTaskStore


def create_rule_feedback_router(store: ReviewTaskStore, access: AccessControl) -> APIRouter:
    """使用审核任务存储创建跨任务反馈队列与处置路由."""
    router = APIRouter(prefix="/api/v1/rule-feedback", tags=["rule-feedback"])

    @router.get("", response_model=RuleFeedbackListResponse, summary="查看跨任务规则反馈队列")
    def list_rule_feedback(
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
        status_filter: Annotated[Literal["open", "triaged", "all"], Query(alias="status")] = "open",
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> RuleFeedbackListResponse:
        """按待处置、已处置或全部筛选, 返回带最新结论的反馈线索."""
        del user
        return store.list_rule_feedback(status_filter, limit, offset)

    @router.post(
        "/{feedback_kind}/{feedback_id}/dispositions",
        response_model=RuleFeedbackItem,
        summary="处置一条规则反馈",
    )
    def triage_rule_feedback(
        feedback_kind: RuleFeedbackKind,
        feedback_id: int,
        request: RuleFeedbackDispositionRequest,
        user: Annotated[User, Depends(access.require(Permission.RULE_WRITE))],
    ) -> RuleFeedbackItem:
        """追加纳入或不纳入规则评估的结论及理由, 不自动修改规则或审批门禁."""
        try:
            return store.triage_rule_feedback(
                feedback_kind,
                feedback_id,
                request.decision,
                request.note,
                actor_for(user, "当前管理员"),
            )
        except ListingTaskNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return router
