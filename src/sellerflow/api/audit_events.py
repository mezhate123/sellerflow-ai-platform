"""统一审计事件检索与 CSV 导出 HTTP 接口."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import ValidationError

from sellerflow.audit.errors import AuditExportTooLargeError
from sellerflow.audit.models import AuditDomain, AuditEventListResponse, AuditEventQuery
from sellerflow.audit.service import AuditService
from sellerflow.auth.access import AccessControl
from sellerflow.auth.models import Permission, User


def create_audit_router(service: AuditService, access: AccessControl) -> APIRouter:
    """使用审计服务创建只读检索和导出路由."""
    router = APIRouter(prefix="/api/v1/audit-events", tags=["audit"])

    @router.get("", response_model=AuditEventListResponse, summary="统一检索审计事件")
    def list_events(
        query: Annotated[AuditEventQuery, Depends(_audit_query)],
        user: Annotated[User, Depends(access.require(Permission.AUDIT_READ))],
    ) -> AuditEventListResponse:
        """跨审核、平台执行和库存事件检索, 默认按发生时间倒序分页."""
        del user
        return service.list_events(query)

    @router.get("/export", summary="导出筛选后的审计事件 CSV")
    def export_events(
        query: Annotated[AuditEventQuery, Depends(_audit_query)],
        user: Annotated[User, Depends(access.require(Permission.AUDIT_READ))],
    ) -> Response:
        """导出当前筛选条件的全部记录; 超量时返回 422 并提示缩小范围."""
        del user
        try:
            content = service.export_csv(query)
        except AuditExportTooLargeError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        filename = f"sellerflow-audit-events-{timestamp}.csv"
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    return router


def _audit_query(
    domain: Annotated[AuditDomain | None, Query(description="审核、执行或库存领域")] = None,
    event_type: Annotated[str | None, Query(max_length=100)] = None,
    actor: Annotated[str | None, Query(max_length=100)] = None,
    q: Annotated[str | None, Query(max_length=200, description="全文关键词")] = None,
    occurred_from: Annotated[datetime | None, Query(description="开始时间, 无时区按 UTC")] = None,
    occurred_to: Annotated[datetime | None, Query(description="结束时间, 无时区按 UTC")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditEventQuery:
    """把查询参数交给统一模型校验, 并把格式错误转换为中文 422 响应."""
    try:
        return AuditEventQuery(
            domain=domain,
            event_type=_optional_text(event_type),
            actor=_optional_text(actor),
            q=_optional_text(q),
            occurred_from=occurred_from,
            occurred_to=occurred_to,
            limit=limit,
            offset=offset,
        )
    except ValidationError as exc:
        message = str(exc.errors()[0].get("msg", "筛选条件格式无效"))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"审计筛选条件无效: {message}",
        ) from exc


def _optional_text(value: str | None) -> str | None:
    """去除查询参数首尾空白并把空字符串视为未筛选."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None
