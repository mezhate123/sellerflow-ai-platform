"""SellerFlow AI 的 HTTP 应用入口."""

import os
from typing import Literal

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel

from sellerflow import __version__
from sellerflow.api.audit_events import create_audit_router
from sellerflow.api.auth import create_auth_router, create_user_admin_router
from sellerflow.api.executions import create_execution_router
from sellerflow.api.inventory_health import create_inventory_health_router
from sellerflow.api.inventory_rule_preview import create_inventory_rule_preview_router
from sellerflow.api.inventory_rules import create_inventory_rule_router
from sellerflow.api.inventory_sync import create_inventory_sync_router
from sellerflow.api.listing_drafts import create_listing_draft_router
from sellerflow.api.review_metrics import create_review_metrics_router
from sellerflow.api.review_sla import create_review_sla_router
from sellerflow.api.rule_feedback import create_rule_feedback_router
from sellerflow.audit.service import AuditService
from sellerflow.auth.access import AccessControl
from sellerflow.auth.store import AuthStore
from sellerflow.database import database_readiness_error
from sellerflow.execution.sandbox import PlatformAdapter, SandboxPlatformAdapter
from sellerflow.execution.service import PlatformExecutionService
from sellerflow.execution.shopify_simulator import (
    ShopifySimulator,
    create_shopify_simulator_adapter,
)
from sellerflow.execution.store import ExecutionStore
from sellerflow.inventory_sync.service import InventorySyncService
from sellerflow.inventory_sync.simulator import InventorySimulator
from sellerflow.inventory_sync.source import InventorySourceAdapter
from sellerflow.inventory_sync.store import InventorySyncStore
from sellerflow.listing.provider import (
    DeepSeekListingGenerator,
    ListingGenerator,
    LocalListingGenerator,
)
from sellerflow.listing.review_sla_store import ReviewSlaStore
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.observability import (
    RequestObservabilityMiddleware,
    internal_server_error_response,
)
from sellerflow.rules.preview import InventoryRulePreviewService
from sellerflow.rules.store import InventoryRuleStore


class HealthResponse(BaseModel):
    """健康检查接口返回的数据结构."""

    status: Literal["ok"] = "ok"


def create_app(
    generator: ListingGenerator | None = None,
    task_store: ReviewTaskStore | None = None,
    execution_store: ExecutionStore | None = None,
    platform_adapter: PlatformAdapter | None = None,
    auth_enabled: bool = True,
    cookie_secure: bool = False,
    inventory_source_adapter: InventorySourceAdapter | None = None,
    shopify_adapter: PlatformAdapter | None = None,
) -> FastAPI:
    """创建并配置 HTTP 应用, 可显式注入模拟模型、临时数据库和平台适配器."""
    application = FastAPI(title="SellerFlow AI", version=__version__)
    # 观测中间件位于业务路由外、服务器异常处理内, 所有业务响应保持原状态码和正文.
    application.add_middleware(RequestObservabilityMiddleware)
    # 未处理异常仍按默认 500 文本返回, 仅额外携带服务端确认过的请求编号.
    application.add_exception_handler(Exception, internal_server_error_response)
    # 正式运行时从环境变量或 .env 读取模型配置; 测试时使用外部传入的生成器.
    listing_generator = (
        generator if generator is not None else DeepSeekListingGenerator.from_environment()
    )
    # 未传入任务存储时使用本地 SQLite 文件; 数据库只有真正发生请求时才会创建.
    review_store = task_store if task_store is not None else ReviewTaskStore.from_environment()
    database_target = review_store.database_target
    auth_store = AuthStore(database_target)
    auth_store.ensure_schema()
    access = AccessControl(auth_store, enabled=auth_enabled)
    application.include_router(create_auth_router(auth_store, access, cookie_secure=cookie_secure))
    application.include_router(create_user_admin_router(auth_store, access))
    application.include_router(
        create_listing_draft_router(listing_generator, review_store, access, auth_store)
    )
    application.include_router(create_review_metrics_router(review_store, access))
    application.include_router(create_rule_feedback_router(review_store, access))
    # SLA 提醒使用独立追加式表, 只生成站内通知, 不反向修改审核状态或分配关系.
    sla_store = ReviewSlaStore(database_target)
    application.include_router(create_review_sla_router(sla_store, auth_store, access))
    # 执行表与审核任务共用数据库; sandbox 始终可用, Shopify 只由调用方显式注入.
    exec_store = execution_store if execution_store is not None else ExecutionStore(database_target)
    adapter = platform_adapter if platform_adapter is not None else SandboxPlatformAdapter()
    rule_store = InventoryRuleStore(database_target)
    execution_service = PlatformExecutionService(
        review_store,
        exec_store,
        adapter,
        rule_store,
        shopify_adapter=shopify_adapter,
    )
    application.include_router(create_execution_router(execution_service, access))
    application.include_router(create_inventory_health_router(execution_service, access))
    application.include_router(create_inventory_rule_router(rule_store, access))
    # 预演只读取执行快照并模拟候选参数, 不写入规则版本、库存观察或执行动作。
    application.include_router(
        create_inventory_rule_preview_router(
            InventoryRulePreviewService(exec_store),
            access,
        )
    )
    # 库存同步只接受显式注入的真实适配器, 默认未配置时接口返回 503, 不创建运行记录.
    inventory_store = InventorySyncStore(database_target)
    inventory_service = InventorySyncService(
        execution_service,
        inventory_store,
        inventory_source_adapter,
    )
    application.include_router(create_inventory_sync_router(inventory_service, access))
    # 审计中心读取各领域既有不可变记录, 自身只提供只读查询和导出, 不创建第二套影子日志.
    audit_service = AuditService(
        review_store,
        exec_store,
        rule_store,
        inventory_sync_store=inventory_store,
    )
    application.include_router(create_audit_router(audit_service, access))

    @application.get("/health/live", response_model=HealthResponse, tags=["health"])
    async def live() -> HealthResponse:
        """存活检查: 只要应用进程还能处理请求就返回正常."""
        return HealthResponse()

    @application.get("/health/ready", response_model=HealthResponse, tags=["health"])
    async def ready() -> HealthResponse:
        """就绪检查: 数据库可访问且 PostgreSQL 迁移为当前版本时才接收业务流量."""
        error = database_readiness_error(database_target)
        if error is not None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=error,
            )
        return HealthResponse()

    return application


def create_shopify_dev_app() -> FastAPI:
    """显式启用 Shopify 开发测试店适配器, 供受控本机联调明确调用."""
    from sellerflow.execution.shopify import ShopifyPlatformAdapter

    return create_app(shopify_adapter=ShopifyPlatformAdapter.from_environment())


def create_shopify_simulator_app(
    *,
    task_store: ReviewTaskStore | None = None,
    auth_enabled: bool = True,
    cookie_secure: bool = False,
    simulator: ShopifySimulator | None = None,
) -> FastAPI:
    """显式启用本地 Shopify 协议模拟入口, 不读取任何真实 Shopify 配置.

    该入口复用真实 ShopifyPlatformAdapter 与协议请求, 只把出站传输层替换为
    进程内存模拟器和本地确定性草稿生成器, 便于在无模型或店铺凭据时跑通
    任务创建、人工审核、提交、暂停、恢复和对账闭环. 可选参数只用于本地
    装配与测试注入, 不暴露任何对外配置入口.
    """
    return create_app(
        generator=LocalListingGenerator(),
        task_store=task_store,
        auth_enabled=auth_enabled,
        cookie_secure=cookie_secure,
        shopify_adapter=create_shopify_simulator_adapter(simulator),
    )


def create_inventory_simulator_app(
    *,
    task_store: ReviewTaskStore | None = None,
    auth_enabled: bool = True,
    cookie_secure: bool = False,
    simulator: InventorySimulator | None = None,
) -> FastAPI:
    """显式启用本地库存源模拟入口, 不读取真实 ERP、仓库或模型配置.

    该入口复用正式库存同步服务、持久化、幂等与规则执行链, 只把库存源替换成
    进程内确定性场景. 默认先返回零库存再返回补货结果, 便于本地跑通暂停和
    恢复; 可选参数只用于测试注入, 不提供任何 HTTP 故障控制面.
    """
    return create_app(
        generator=LocalListingGenerator(),
        task_store=task_store,
        auth_enabled=auth_enabled,
        cookie_secure=cookie_secure,
        inventory_source_adapter=(simulator if simulator is not None else InventorySimulator()),
    )


# uvicorn 通过 sellerflow.main:app 加载这个模块级应用实例; HTTPS 部署必须开启 Secure Cookie.
app = create_app(cookie_secure=os.getenv("SELLERFLOW_COOKIE_SECURE", "false").lower() == "true")
