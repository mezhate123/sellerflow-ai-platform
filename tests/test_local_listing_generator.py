"""本地确定性上架草稿生成器测试: 凭据隔离、字段解析、依据和风险降级."""

from typing import NoReturn

import httpx
import pytest

from sellerflow.listing.models import ProductSource
from sellerflow.listing.provider import LOCAL_MODEL_NAME, LocalListingGenerator
from sellerflow.listing.review import review_listing, validate_grounding


async def test_local_generator_uses_structured_fields_without_network_or_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """无模型凭据和网络时, 仍应解析中英文结构化字段并生成可核验英文骨架."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "SECRET_LOCAL_DEEPSEEK_9f3a")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://deepseek.invalid.example")

    def fail_http_client(*args: object, **kwargs: object) -> NoReturn:
        """若本地生成路径尝试创建网络客户端, 立即让测试失败."""
        del args, kwargs
        raise AssertionError("本地确定性生成不应创建 HTTP 客户端")

    monkeypatch.setattr(httpx, "AsyncClient", fail_http_client)
    fullwidth_colon = chr(0xFF1A)
    source = ProductSource(
        sku="LOCAL-CUP-001",
        product_name="保温杯",
        source_text=(
            f"品牌{fullwidth_colon}ExampleBrand\n"
            "材质=304 stainless steel\n"
            "Model Number: X1\n"
            "容量: 500 ml\n"
            "包装清单: 未提供\n"
            "内部原文: SECRET_LOCAL_SOURCE_9f3a\n"
            "数据库: postgresql://reviewer:db-secret-9f3a@db.internal/sellerflow\n"
        ),
    )

    generated = await LocalListingGenerator().generate(source)
    validate_grounding(source, generated)

    facts = {fact.field: fact for fact in generated.facts}
    assert LOCAL_MODEL_NAME == "local-deterministic-demo"
    assert set(facts) == {"product_name", "brand", "material", "model_number", "capacity"}
    assert facts["brand"].value == "ExampleBrand"
    assert facts["brand"].evidence == f"品牌{fullwidth_colon}ExampleBrand"
    assert facts["capacity"].value == "500 ml"
    assert "package_contents" not in facts
    assert generated.draft.title.text == "ExampleBrand 500 ml X1 304 stainless steel Product"
    assert generated.draft.title.source_fields == [
        "brand",
        "capacity",
        "model_number",
        "material",
    ]
    assert generated.draft.attributes[0].name == "brand"
    assert generated.draft.attributes[0].value == "ExampleBrand"
    assert review_listing(generated).risk_findings == []

    serialized = generated.model_dump_json()
    for sensitive in (
        "SECRET_LOCAL_DEEPSEEK_9f3a",
        "https://deepseek.invalid.example",
        "SECRET_LOCAL_SOURCE_9f3a",
        "postgresql://reviewer:db-secret-9f3a@db.internal/sellerflow",
    ):
        assert sensitive not in serialized


@pytest.mark.parametrize("missing_value", ["未提供", "待确认", "TBD", "N/A", "not available"])
async def test_local_generator_does_not_promote_explicit_missing_values(
    missing_value: str,
) -> None:
    """明确标记为缺失或待确认的字段不得被包装成商品事实或草稿属性."""
    source = ProductSource(
        sku="LOCAL-MISSING-001",
        product_name="Simple Bottle",
        source_text=f"品牌: ExampleBrand\n材质: {missing_value}",
    )

    generated = await LocalListingGenerator().generate(source)
    validate_grounding(source, generated)

    assert {fact.field for fact in generated.facts} == {"product_name", "brand"}
    assert generated.draft.attributes[0].name == "brand"
    assert all(attribute.name != "material" for attribute in generated.draft.attributes)
    assert missing_value not in generated.draft.model_dump_json()


async def test_local_generator_falls_back_to_neutral_draft_for_risk_terms() -> None:
    """结构化事实命中风险词时, 草稿使用不重复原文的中性英文骨架."""
    source = ProductSource(
        sku="LOCAL-RISK-001",
        product_name="Best Food-Grade Bottle",
        source_text=(
            "品牌: ExampleBrand\n材质: food-grade stainless steel\n功能: 100% leak-proof\n"
        ),
    )

    generated = await LocalListingGenerator().generate(source)
    validate_grounding(source, generated)

    assert review_listing(generated).risk_findings == []
    assert generated.draft.title.text == "Product Listing Draft"
    assert generated.draft.key_points[0].text == (
        "Submitted product facts are ready for human review."
    )
    assert generated.draft.search_terms == ["product draft"]
    assert generated.draft.attributes == []
    draft_json = generated.draft.model_dump_json().casefold()
    for risk_term in ("best", "food-grade", "100%", "leak-proof"):
        assert risk_term not in draft_json
    fact_values = {fact.field: fact.value for fact in generated.facts}
    assert fact_values["material"] == "food-grade stainless steel"


async def test_local_generator_is_deterministic_and_keeps_english_product_title() -> None:
    """同一输入应重复得到完全一致的输出, 英文商品名可直接作为标题."""
    source = ProductSource(
        sku="LOCAL-BOTTLE-001",
        product_name="Stainless Steel Bottle",
        source_text="Brand: ExampleBrand\nMaterial: 304 stainless steel",
    )
    generator = LocalListingGenerator()

    first = await generator.generate(source)
    second = await generator.generate(source)
    validate_grounding(source, first)

    assert first == second
    assert first.draft.title.text == "Stainless Steel Bottle"
    assert first.draft.title.source_fields == ["product_name"]
    assert first.draft.search_terms[0] == "stainless steel bottle"
