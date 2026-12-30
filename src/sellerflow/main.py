"""SellerFlow AI 的 HTTP 应用入口."""

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

from sellerflow import __version__
from sellerflow.api.listing_drafts import create_listing_draft_router
from sellerflow.listing.provider import DeepSeekListingGenerator, ListingGenerator
from sellerflow.listing.task_store import ReviewTaskStore


class HealthResponse(BaseModel):
    """健康检查接口返回的数据结构."""

    status: Literal["ok"] = "ok"


def create_app(
    generator: ListingGenerator | None = None,
    task_store: ReviewTaskStore | None = None,
) -> FastAPI:
    """创建并配置 HTTP 应用, 测试时可以注入模拟模型和临时数据库."""
    application = FastAPI(title="SellerFlow AI", version=__version__)
    # 正式运行时从环境变量或 .env 读取模型配置; 测试时使用外部传入的生成器.
    listing_generator = (
        generator if generator is not None else DeepSeekListingGenerator.from_environment()
    )
    # 未传入任务存储时使用本地 SQLite 文件; 数据库只有真正发生请求时才会创建.
    review_store = task_store if task_store is not None else ReviewTaskStore.from_environment()
    application.include_router(create_listing_draft_router(listing_generator, review_store))

    @application.get("/health/live", response_model=HealthResponse, tags=["health"])
    async def live() -> HealthResponse:
        """存活检查: 只要应用进程还能处理请求就返回正常."""
        return HealthResponse()

    @application.get("/health/ready", response_model=HealthResponse, tags=["health"])
    async def ready() -> HealthResponse:
        """就绪检查: 当前版本不依赖外部资源, 因此启动后即可接收请求."""
        return HealthResponse()

    return application


# uvicorn 通过 sellerflow.main:app 加载这个模块级应用实例.
app = create_app()
