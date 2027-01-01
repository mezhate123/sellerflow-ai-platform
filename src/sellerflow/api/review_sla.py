"""审核 SLA 站内提醒的认证 HTTP 接口."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from sellerflow.auth.access import AccessControl
from sellerflow.auth.models import Permission, Role, User
from sellerflow.auth.store import AuthStore
from sellerflow.listing.review_sla_models import (
    ReviewSlaNotificationListResponse,
    ReviewSlaNotificationRecord,
    ReviewSlaScanRequest,
    ReviewSlaScanResponse,
)
from sellerflow.listing.review_sla_store import (
    ReviewSlaNotificationNotFoundError,
    ReviewSlaStore,
)


def create_review_sla_router(
    store: ReviewSlaStore,
    auth_store: AuthStore,
    access: AccessControl,
) -> APIRouter:
    """创建管理员扫描、个人提醒列表和幂等已读接口."""
    router = APIRouter(prefix="/api/v1/review-sla", tags=["review-sla"])

    @router.post(
        "/scan",
        response_model=ReviewSlaScanResponse,
        summary="扫描审核 SLA 并生成站内提醒",
    )
    def scan(
        request: ReviewSlaScanRequest,
        user: Annotated[User, Depends(access.require(Permission.LISTING_EDIT))],
    ) -> ReviewSlaScanResponse:
        """仅管理员可触发扫描; 重复扫描幂等, 不改变任务状态和负责人."""
        if user.role is not Role.ADMIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="只有管理员可以扫描审核 SLA 提醒",
            )
        return store.scan(
            upcoming_minutes=request.upcoming_minutes,
            escalation_minutes=request.escalation_minutes,
            users=auth_store.list_users(),
            fallback_user=user,
            auth_enabled=access.enabled,
            now=datetime.now(UTC),
        )

    @router.get(
        "/notifications",
        response_model=ReviewSlaNotificationListResponse,
        summary="查看当前用户的审核 SLA 站内提醒",
    )
    def list_notifications(
        user: Annotated[User, Depends(access.require(Permission.LISTING_READ))],
        unread_only: Annotated[bool, Query()] = False,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> ReviewSlaNotificationListResponse:
        """只返回当前登录用户自己的提醒, 从未读过滤并稳定分页."""
        return store.list_notifications(
            user.id,
            unread_only=unread_only,
            limit=limit,
            offset=offset,
        )

    @router.post(
        "/notifications/{notification_id}/read",
        response_model=ReviewSlaNotificationRecord,
        summary="将当前用户的一条审核 SLA 提醒标记已读",
    )
    def mark_notification_read(
        notification_id: int,
        user: Annotated[User, Depends(access.require(Permission.LISTING_EDIT))],
    ) -> ReviewSlaNotificationRecord:
        """重复标记保持幂等; 非接收人统一返回 404 以避免泄露归属."""
        try:
            return store.mark_read(notification_id, user.id)
        except ReviewSlaNotificationNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc

    return router
