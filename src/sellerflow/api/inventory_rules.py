"""sandbox 库存规则配置与版本历史的 HTTP 接口."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from sellerflow.auth.access import AccessControl, actor_for
from sellerflow.auth.models import Permission, User
from sellerflow.rules.errors import (
    RuleIdempotencyConflictError,
    RuleNotFoundError,
    RuleVersionConflictError,
)
from sellerflow.rules.models import InventoryRuleHistory, InventoryRuleUpdateRequest
from sellerflow.rules.store import InventoryRuleStore


def create_inventory_rule_router(store: InventoryRuleStore, access: AccessControl) -> APIRouter:
    """创建规则配置路由; 当前只暴露已接入执行链路的 sandbox 库存规则."""
    router = APIRouter(prefix="/api/v1/inventory-rules", tags=["inventory-rules"])

    @router.get(
        "/sandbox-low-stock-pause",
        response_model=InventoryRuleHistory,
        summary="查看 sandbox 低库存暂停规则与版本历史",
    )
    def get_inventory_rule(
        user: Annotated[User, Depends(access.require(Permission.RULE_READ))],
    ) -> InventoryRuleHistory:
        """返回当前生效配置和全部不可变版本, 首次访问初始化默认版本."""
        del user
        try:
            return store.get_history()
        except RuleNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.put(
        "/sandbox-low-stock-pause",
        response_model=InventoryRuleHistory,
        summary="追加 sandbox 低库存暂停规则版本",
    )
    def update_inventory_rule(
        request: InventoryRuleUpdateRequest,
        user: Annotated[User, Depends(access.require(Permission.RULE_WRITE))],
    ) -> InventoryRuleHistory:
        """检查预期版本与幂等键后追加新版本; 更新只影响后续库存上报."""
        trusted_request = request.model_copy(update={"actor": actor_for(user, request.actor)})
        try:
            return store.update(trusted_request)
        except (RuleVersionConflictError, RuleIdempotencyConflictError) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except RuleNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return router
