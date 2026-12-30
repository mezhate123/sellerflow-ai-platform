"""上架草稿 HTTP 接口的自动化测试."""

from pathlib import Path
from typing import Any

import httpx
import pytest

from sellerflow.listing.errors import (
    AIProviderNotConfiguredError,
    AIProviderRequestError,
)
from sellerflow.listing.models import (
    DraftAttribute,
    GeneratedListingContent,
    GroundedText,
    ListingDraft,
    ListingFact,
    ProductSource,
)
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app

# 测试请求体: 与真实接口相同, 但由模拟生成器返回固定结果.
SOURCE_PAYLOAD: dict[str, Any] = {
    "sku": "BTL-500-BLK",
    "product_name": "Insulated Bottle",
    "target_marketplace": "amazon_us",
    "source_text": "品牌: ExampleBrand\n材质: 304 stainless steel\n颜色: Matte Black\n容量: 500ml",
}


def make_content() -> GeneratedListingContent:
    """构造带原文依据的固定草稿, 避免接口测试依赖真实模型."""
    return GeneratedListingContent(
        facts=[
            ListingFact(field="brand", value="ExampleBrand", evidence="品牌: ExampleBrand"),
            ListingFact(
                field="material", value="304 stainless steel", evidence="材质: 304 stainless steel"
            ),
            ListingFact(field="color", value="Matte Black", evidence="颜色: Matte Black"),
            ListingFact(field="capacity", value="500ml", evidence="容量: 500ml"),
        ],
        draft=ListingDraft(
            title=GroundedText(
                text="ExampleBrand 500ml Insulated Bottle, Matte Black",
                source_fields=["brand", "capacity", "color"],
            ),
            key_points=[
                GroundedText(text="Made with 304 stainless steel.", source_fields=["material"])
            ],
            description=GroundedText(
                text="An insulated bottle from ExampleBrand in Matte Black.",
                source_fields=["brand", "color"],
            ),
            search_terms=["insulated bottle", "500ml water bottle"],
            attributes=[
                DraftAttribute(
                    name="material", value="304 stainless steel", source_fields=["material"]
                )
            ],
        ),
    )


class FakeGenerator:
    """可控制返回内容或异常的模拟生成器, 用来隔离网络和模型成本."""

    def __init__(
        self,
        content: GeneratedListingContent | None = None,
        error: Exception | None = None,
    ) -> None:
        self._content = content
        self._error = error
        self.received: list[ProductSource] = []

    @property
    def model_name(self) -> str:
        """返回固定的模拟模型名称, 供响应断言使用."""
        return "fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """记录收到的商品资料, 并按配置返回结果或抛出异常."""
        self.received.append(source)
        if self._error is not None:
            raise self._error
        assert self._content is not None
        return self._content


@pytest.fixture
def task_store(tmp_path: Path) -> ReviewTaskStore:
    """每个测试使用独立临时数据库, 避免任务互相影响或写入项目目录."""
    return ReviewTaskStore(tmp_path / "sellerflow-test.db")


async def post_listing(
    generator: FakeGenerator,
    task_store: ReviewTaskStore,
    payload: dict[str, Any] = SOURCE_PAYLOAD,
) -> httpx.Response:
    """在内存中启动测试应用并提交一份上架草稿请求."""
    app = create_app(generator=generator, task_store=task_store, auth_enabled=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.post("/api/v1/listing-drafts", json=payload)


async def test_listing_endpoint_returns_grounded_draft_and_review(
    task_store: ReviewTaskStore,
) -> None:
    """正常生成时, 接口应返回草稿、依据、检查报告和待审核状态."""
    generator = FakeGenerator(content=make_content())

    response = await post_listing(generator, task_store)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "needs_review"
    assert body["sku"] == "BTL-500-BLK"
    assert body["target_marketplace"] == "amazon_us"
    assert body["generator_model"] == "fake-model"
    assert body["draft"]["title"]["source_fields"] == ["brand", "capacity", "color"]
    assert body["review"]["missing_fields"] == ["dimensions", "weight", "package_contents"]
    assert body["review"]["risk_findings"] == []
    assert body["review"]["requires_human_review"] is True
    assert body["current_version"] == 1
    assert body["original_draft"] == body["draft"]
    assert len(body["history"]) == 1
    assert body["history"][0]["event_type"] == "created"
    assert generator.received == [ProductSource.model_validate(SOURCE_PAYLOAD)]


async def test_listing_endpoint_rejects_ungrounded_evidence(
    task_store: ReviewTaskStore,
) -> None:
    """模型依据无法在原文核对时, 接口应返回 502 和中文错误说明."""
    content = make_content()
    content.facts[0] = ListingFact(
        field="brand", value="ExampleBrand", evidence="品牌: NotInSource"
    )

    response = await post_listing(FakeGenerator(content=content), task_store)

    assert response.status_code == 502
    assert "依据无法在原始资料中核对" in response.json()["detail"]
    assert task_store.list_tasks(status=None, limit=20, offset=0).total == 0


async def test_listing_endpoint_rejects_unknown_fact_references(
    task_store: ReviewTaskStore,
) -> None:
    """草稿引用未提取的事实时, 接口应返回 502 并指出对应字段."""
    content = make_content()
    content.draft.description.source_fields = ["brand", "warranty"]

    response = await post_listing(FakeGenerator(content=content), task_store)

    assert response.status_code == 502
    assert "warranty" in response.json()["detail"]
    assert task_store.list_tasks(status=None, limit=20, offset=0).total == 0


async def test_listing_endpoint_reports_missing_ai_configuration(
    task_store: ReviewTaskStore,
) -> None:
    """未配置模型凭据时, 接口应返回 503, 表示服务暂不可用."""
    response = await post_listing(
        FakeGenerator(error=AIProviderNotConfiguredError("AI 服务未配置")), task_store
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "AI 服务未配置"}
    assert task_store.list_tasks(status=None, limit=20, offset=0).total == 0


async def test_listing_endpoint_maps_provider_failure_to_bad_gateway(
    task_store: ReviewTaskStore,
) -> None:
    """上游模型请求失败时, 接口应返回 502, 避免泄露底层细节."""
    response = await post_listing(
        FakeGenerator(error=AIProviderRequestError("AI 服务暂时不可用")), task_store
    )

    assert response.status_code == 502
    assert response.json() == {"detail": "AI 服务暂时不可用"}
    assert task_store.list_tasks(status=None, limit=20, offset=0).total == 0


async def test_listing_endpoint_validates_request_body(task_store: ReviewTaskStore) -> None:
    """商品名称为空时, FastAPI 应通过请求模型校验直接返回 422."""
    response = await post_listing(
        FakeGenerator(content=make_content()),
        task_store,
        payload={"sku": "BTL-500-BLK", "product_name": "", "source_text": "Brand: A"},
    )

    assert response.status_code == 422
