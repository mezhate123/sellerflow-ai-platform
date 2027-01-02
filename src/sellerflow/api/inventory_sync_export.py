"""库存同步运行 CSV 导出 HTTP 接口."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from sellerflow.auth.access import AccessControl
from sellerflow.auth.models import Permission, User
from sellerflow.inventory_sync.errors import InventorySyncExportTooLargeError
from sellerflow.inventory_sync.export import export_inventory_sync_runs
from sellerflow.inventory_sync.store import InventorySyncStore


def create_inventory_sync_export_router(
    store: InventorySyncStore,
    access: AccessControl,
) -> APIRouter:
    """创建复用执行读取权限的库存同步运行只读导出路由."""
    router = APIRouter(prefix="/api/v1/inventory-sync", tags=["inventory-sync"])

    @router.get("/runs/export", summary="导出库存同步运行 CSV")
    def export_runs(
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_READ))],
    ) -> Response:
        """导出白名单运行摘要; 超过上限时返回固定中文 422 而不截断."""
        del user
        try:
            content, filename = export_inventory_sync_runs(store)
        except InventorySyncExportTooLargeError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    return router
