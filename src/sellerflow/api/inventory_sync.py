"""库存同步运行创建、列表和详情 HTTP 接口."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from sellerflow.auth.access import AccessControl, actor_for
from sellerflow.auth.models import Permission, User
from sellerflow.inventory_sync.errors import (
    InventorySourceUnavailableError,
    InventorySyncIdempotencyConflictError,
    InventorySyncNotFoundError,
    InventorySyncNotRetryableError,
)
from sellerflow.inventory_sync.models import (
    InventorySyncRetryRequest,
    InventorySyncRunDetail,
    InventorySyncRunListResponse,
    InventorySyncRunRequest,
)
from sellerflow.inventory_sync.service import InventorySyncService


def create_inventory_sync_router(
    service: InventorySyncService,
    access: AccessControl,
) -> APIRouter:
    """使用已装配的同步服务和认证依赖创建库存同步路由."""
    router = APIRouter(prefix="/api/v1/inventory-sync", tags=["inventory-sync"])

    @router.post(
        "/runs",
        response_model=InventorySyncRunDetail,
        summary="拉取库存源快照并应用自动上下架规则",
    )
    async def create_run(
        request: InventorySyncRunRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> InventorySyncRunDetail:
        """按幂等键发起同步; 未配置真实库存源时明确返回 503."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        try:
            return await service.run(trusted_request)
        except InventorySourceUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        except InventorySyncIdempotencyConflictError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc

    @router.post(
        "/runs/{run_id}/retry",
        response_model=InventorySyncRunDetail,
        summary="重试失败或部分失败的库存同步运行",
    )
    async def retry_run(
        run_id: str,
        request: InventorySyncRetryRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> InventorySyncRunDetail:
        """创建带来源谱系的新运行, 不修改原失败记录或复用它的事件."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        try:
            return await service.retry_failed_run(run_id, trusted_request)
        except InventorySyncNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except InventorySyncNotRetryableError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except InventorySyncIdempotencyConflictError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except InventorySourceUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc

    @router.get(
        "/runs",
        response_model=InventorySyncRunListResponse,
        summary="查询库存同步运行列表",
    )
    def list_runs(
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_READ))],
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> InventorySyncRunListResponse:
        """按最近更新时间返回同步摘要, 不返回完整快照内容."""
        del user
        return service.list_runs(limit=limit, offset=offset)

    @router.get(
        "/runs/{run_id}",
        response_model=InventorySyncRunDetail,
        summary="查看库存同步运行详情",
    )
    def get_run(
        run_id: str,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_READ))],
    ) -> InventorySyncRunDetail:
        """读取单次同步运行及逐项规则处理结果."""
        del user
        try:
            return service.get_run(run_id)
        except InventorySyncNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc

    return router
