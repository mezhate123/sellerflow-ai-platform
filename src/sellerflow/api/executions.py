"""平台执行任务查询、提交、暂停、恢复与对账 HTTP 接口."""

from collections.abc import Awaitable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from sellerflow.auth.access import AccessControl, actor_for
from sellerflow.auth.models import Permission, User
from sellerflow.execution.errors import (
    ExecutionNotFoundError,
    IdempotencyConflictError,
    InvalidExecutionStateError,
    PlatformNotConfiguredError,
)
from sellerflow.execution.models import (
    ExecutionActionRequest,
    ExecutionDetail,
    ExecutionListResponse,
    ExecutionPlatform,
    ExecutionPlatformListResponse,
    ExecutionStatus,
    InventoryBatchRequest,
    InventoryBatchResponse,
    InventoryUpdateRequest,
    RetryExecutionRequest,
    SeasonalScheduleApplyRequest,
    SeasonalScheduleResponse,
    SubmitListingRequest,
)
from sellerflow.execution.service import PlatformExecutionService

# 限制分页偏移可避免超出 SQLite 整数范围引发 500, 同时与趋势查询的越界语义保持一致.
MAX_EXECUTION_LIST_OFFSET = 10_000


def create_execution_router(service: PlatformExecutionService, access: AccessControl) -> APIRouter:
    """使用已装配的服务创建平台执行路由."""
    router = APIRouter(prefix="/api/v1/executions", tags=["platform-executions"])

    @router.post("/listings", response_model=ExecutionDetail, summary="将已批准草稿提交到平台")
    async def submit_listing(
        request: SubmitListingRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> ExecutionDetail:
        """提交已审核定稿到已装配平台; 未配置目标连接器时返回 503."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        try:
            return await service.submit_listing(trusted_request)
        except PlatformNotConfiguredError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        except (InvalidExecutionStateError, IdempotencyConflictError) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except ExecutionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.post(
        "/inventory/batch",
        response_model=InventoryBatchResponse,
        summary="批量导入库存并执行自动上下架规则",
    )
    async def batch_update_inventory(
        request: InventoryBatchRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> InventoryBatchResponse:
        """按 SKU 清单逐项评估; 未知或归属不唯一的 SKU 跳过并返回原因."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        return await service.batch_update_inventory(trusted_request)

    @router.post(
        "/seasonal/apply",
        response_model=SeasonalScheduleResponse,
        summary="手动应用季节性暂停或恢复窗口",
    )
    async def apply_seasonal_schedule(
        request: SeasonalScheduleApplyRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> SeasonalScheduleResponse:
        """按 UTC 阶段逐项处理; 不启动后台调度器, 缺失任务和单项失败不阻断整批."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        return await service.apply_seasonal_schedule(trusted_request)

    @router.get("", response_model=ExecutionListResponse, summary="查询平台执行任务列表")
    def list_executions(
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_READ))],
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0, le=MAX_EXECUTION_LIST_OFFSET)] = 0,
        platform: Annotated[ExecutionPlatform | None, Query()] = None,
        execution_status: Annotated[ExecutionStatus | None, Query(alias="status")] = None,
    ) -> ExecutionListResponse:
        """按平台与状态筛选后分页返回执行任务, total 为过滤后的总数."""
        del user
        return service.list_executions(
            limit=limit,
            offset=offset,
            platform=platform,
            status=execution_status,
        )

    # 平台能力路径必须位于动态 execution_id 路由之前, 否则会被当成任务编号捕获.
    @router.get(
        "/platforms",
        response_model=ExecutionPlatformListResponse,
        summary="查询当前进程可用的平台连接器",
    )
    def list_platform_capabilities(
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_READ))],
    ) -> ExecutionPlatformListResponse:
        """只返回平台标识与是否可用; 未认证返回 401, 不暴露任何凭据或配置."""
        del user
        return service.platform_capabilities()

    @router.get("/{execution_id}", response_model=ExecutionDetail, summary="查看平台执行任务详情")
    def get_execution(
        execution_id: str,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_READ))],
    ) -> ExecutionDetail:
        """读取单个执行任务及完整时间线."""
        del user
        try:
            return service.get_execution(execution_id)
        except ExecutionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.post("/{execution_id}/pause", response_model=ExecutionDetail, summary="暂停平台商品")
    async def pause_listing(
        execution_id: str,
        request: ExecutionActionRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> ExecutionDetail:
        """幂等暂停已上架商品, 并读取确认状态."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        return await _run_action(service.pause_listing(execution_id, trusted_request))

    @router.post("/{execution_id}/resume", response_model=ExecutionDetail, summary="恢复平台商品")
    async def resume_listing(
        execution_id: str,
        request: ExecutionActionRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> ExecutionDetail:
        """幂等恢复已暂停商品, 并读取确认状态."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        return await _run_action(service.resume_listing(execution_id, trusted_request))

    @router.post(
        "/{execution_id}/reconcile", response_model=ExecutionDetail, summary="对账未知结果"
    )
    async def reconcile_execution(
        execution_id: str,
        request: ExecutionActionRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> ExecutionDetail:
        """读回平台真实状态, 不盲目重试结果未知的外部写入."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        return await _run_action(service.reconcile(execution_id, trusted_request))

    @router.post(
        "/{execution_id}/retry",
        response_model=ExecutionDetail,
        summary="重试已确认没有平台副作用的失败动作",
    )
    async def retry_failed_execution(
        execution_id: str,
        request: RetryExecutionRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> ExecutionDetail:
        """追加新的幂等动作和原因; 未知结果、正常动作及已有替代执行会被拒绝."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        return await _run_action(service.retry_failed_action(execution_id, trusted_request))

    @router.post(
        "/{execution_id}/inventory",
        response_model=ExecutionDetail,
        summary="上报库存并执行自动上下架规则",
    )
    async def update_inventory(
        execution_id: str,
        request: InventoryUpdateRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> ExecutionDetail:
        """库存为 0 自动暂停; 补货仅恢复由库存规则暂停的商品."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        return await _run_action(service.update_inventory(execution_id, trusted_request))

    return router


async def _run_action(awaitable: Awaitable[ExecutionDetail]) -> ExecutionDetail:
    """统一映射执行动作异常, 防止路由函数重复处理业务错误."""
    try:
        # 服务层返回协程, 这里统一等待并把领域异常映射为 HTTP 错误.
        return await awaitable
    except ExecutionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (InvalidExecutionStateError, IdempotencyConflictError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PlatformNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
