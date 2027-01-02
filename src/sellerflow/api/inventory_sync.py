"""库存同步运行创建、列表和详情 HTTP 接口."""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.responses import Response

from sellerflow.auth.access import AccessControl, actor_for
from sellerflow.auth.models import Permission, User
from sellerflow.inventory_sync.errors import (
    InventorySourceUnavailableError,
    InventorySyncIdempotencyConflictError,
    InventorySyncNotFoundError,
    InventorySyncNotRetryableError,
)
from sellerflow.inventory_sync.models import (
    INVENTORY_SOURCE_MAX_LENGTH,
    INVENTORY_SOURCE_PATTERN,
    InventorySyncRetryRequest,
    InventorySyncRunDetail,
    InventorySyncRunListResponse,
    InventorySyncRunRequest,
    InventorySyncRunStatus,
)
from sellerflow.inventory_sync.service import InventorySyncService


class _SanitizedRunListRoute(APIRoute):
    """把运行列表参数校验错误替换为固定 422, 避免回显外部查询值."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """包装列表路由处理器, 只拦截参数校验异常."""
        original_handler = super().get_route_handler()

        async def sanitized_handler(request: Request) -> Response:
            """返回不包含原始查询字符串的固定中文 422 响应."""
            try:
                return await original_handler(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    content={"detail": "库存同步筛选或分页参数无效"},
                )

        return sanitized_handler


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

    run_list_router = APIRouter(route_class=_SanitizedRunListRoute)

    @run_list_router.get(
        "/runs",
        response_model=InventorySyncRunListResponse,
        summary="查询库存同步运行列表",
    )
    def list_runs(
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_READ))],
        source: Annotated[
            str | None,
            Query(
                min_length=1,
                max_length=INVENTORY_SOURCE_MAX_LENGTH,
                pattern=INVENTORY_SOURCE_PATTERN,
                description="按来源标识精确筛选, 不传时返回全部来源",
            ),
        ] = None,
        run_status: Annotated[
            InventorySyncRunStatus | None,
            Query(alias="status", description="按运行状态筛选, 不传时不限制状态"),
        ] = None,
        retry_only: Annotated[
            bool | None,
            Query(description="true 只看重试运行, false 只看非重试运行, 不传时不限"),
        ] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> InventorySyncRunListResponse:
        """按来源、状态和重试谱系筛选后返回稳定分页摘要, 不返回完整快照内容."""
        del user
        return service.list_runs(
            limit=limit,
            offset=offset,
            source=source,
            status=run_status,
            retry_only=retry_only,
        )

    router.include_router(run_list_router)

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
