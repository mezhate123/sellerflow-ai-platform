"""库存健康与补货待办的只读 HTTP 接口."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from sellerflow.auth.access import AccessControl
from sellerflow.auth.models import Permission, User
from sellerflow.execution.models import InventoryHealthIssue, InventoryHealthResponse
from sellerflow.execution.service import PlatformExecutionService


def create_inventory_health_router(
    service: PlatformExecutionService, access: AccessControl
) -> APIRouter:
    """使用执行服务创建库存健康只读路由."""
    router = APIRouter(prefix="/api/v1/inventory-health", tags=["inventory-health"])

    @router.get(
        "",
        response_model=InventoryHealthResponse,
        summary="查询库存健康汇总与补货待办",
    )
    def get_inventory_health(
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_READ))],
        issue_filter: InventoryHealthIssue | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> InventoryHealthResponse:
        """按问题标签筛选待办; 摘要始终统计全部执行记录, 分页只作用于当前清单."""
        del user
        return service.get_inventory_health(
            issue_filter=issue_filter,
            limit=limit,
            offset=offset,
        )

    return router
