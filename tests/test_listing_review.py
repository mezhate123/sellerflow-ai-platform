"""上架草稿的原文依据核对与确定性检查规则测试."""

import pytest

from sellerflow.listing.errors import InvalidAIResponseError
from sellerflow.listing.models import (
    DraftAttribute,
    GeneratedListingContent,
    GroundedText,
    ListingDraft,
    ListingFact,
    ProductSource,
)
from sellerflow.listing.review import review_listing, validate_grounding

# 测试用商品资料: 故意不提供尺寸、重量和包装清单, 用来验证缺失字段提示.
SOURCE = ProductSource(
    sku="BTL-500-BLK",
    product_name="Insulated Bottle",
    source_text=("品牌: ExampleBrand\n材质: 304 stainless steel\n颜色: Matte Black\n容量: 500ml"),
)


def make_content(*, title_text: str = "ExampleBrand Insulated Bottle") -> GeneratedListingContent:
    """构造带原文依据的草稿对象, 可按用例替换标题文案."""
    facts = [
        ListingFact(field="brand", value="ExampleBrand", evidence="品牌: ExampleBrand"),
        ListingFact(
            field="material", value="304 stainless steel", evidence="材质: 304 stainless steel"
        ),
        ListingFact(field="color", value="Matte Black", evidence="颜色: Matte Black"),
        ListingFact(field="capacity", value="500ml", evidence="容量: 500ml"),
    ]
    draft = ListingDraft(
        title=GroundedText(text=title_text, source_fields=["brand", "material"]),
        key_points=[
            GroundedText(
                text="Made with 304 stainless steel and finished in Matte Black.",
                source_fields=["material", "color"],
            )
        ],
        description=GroundedText(
            text="A 500ml insulated bottle from ExampleBrand in Matte Black.",
            source_fields=["brand", "capacity", "color"],
        ),
        search_terms=["insulated bottle", "stainless steel bottle", "500ml water bottle"],
        attributes=[
            DraftAttribute(
                name="material",
                value="304 stainless steel",
                source_fields=["material"],
            )
        ],
    )
    return GeneratedListingContent(facts=facts, draft=draft)


def test_grounding_accepts_exact_quotes_and_known_field_references() -> None:
    """事实依据全部来自原文且文案只引用已知字段时, 核验应通过."""
    validate_grounding(SOURCE, make_content())


def test_grounding_rejects_evidence_that_is_not_in_the_source() -> None:
    """模型给出原文中不存在的 evidence 时, 应拒绝整份草稿."""
    content = make_content()
    content.facts[0] = ListingFact(
        field="brand", value="ExampleBrand", evidence="品牌: AnotherBrand"
    )

    with pytest.raises(InvalidAIResponseError, match="brand"):
        validate_grounding(SOURCE, content)


def test_grounding_rejects_references_to_unknown_facts() -> None:
    """文案引用未提取的 weight 字段时, 应报告不存在的字段引用."""
    content = make_content()
    content.draft.title.source_fields = ["brand", "weight"]

    with pytest.raises(InvalidAIResponseError, match="weight"):
        validate_grounding(SOURCE, content)


def test_review_reports_missing_core_fields() -> None:
    """草稿缺少尺寸、重量和包装清单时, 检查报告应逐一列出."""
    report = review_listing(make_content())

    assert report.missing_fields == ["dimensions", "weight", "package_contents"]
    assert report.risk_findings == []
    assert report.requires_human_review is True


def test_review_flags_absolute_and_guaranteed_language() -> None:
    """标题包含 Best 和 Guaranteed 等表达时, 应命中对应风险规则."""
    report = review_listing(make_content(title_text="Best Bottle, 100% Guaranteed"))
    codes = {finding.code for finding in report.risk_findings}

    assert {"absolute_superlative", "unconditional_guarantee"} <= codes
    assert all(finding.section == "title" for finding in report.risk_findings)


def test_review_flags_health_environmental_and_durability_claims() -> None:
    """描述包含医疗、环保和耐用宣称时, 应分别命中对应风险规则."""
    content = make_content()
    content.draft.description.text = (
        "FDA approved, waterproof, and made from 100% recyclable eco-friendly material."
    )

    report = review_listing(content)
    codes = {finding.code for finding in report.risk_findings}

    assert {"health_or_safety_claim", "durability_claim", "environmental_claim"} <= codes


def test_review_flags_material_safety_claims_in_every_buyer_facing_section() -> None:
    """真实保温杯漏报回归: 食品级和 BPA-free 等宣称在搜索词与属性中也不能漏检."""
    content = make_content()
    content.draft.key_points[0].text = "Food-grade PP lid with a silicone sealing ring."
    content.draft.description.text = "A food-safe insulated bottle for daily drinks."
    content.draft.search_terms = ["BPA-free insulated bottle", "stainless steel bottle"]
    content.draft.attributes[0].value = "LFGB certified stainless steel"

    report = review_listing(content)
    material_findings = [
        finding for finding in report.risk_findings if finding.code == "material_safety_claim"
    ]

    assert {finding.section for finding in material_findings} == {
        "key_points[0]",
        "description",
        "search_terms[0]",
        "attributes[0]",
    }
    material_issues = [
        issue for issue in report.issues if issue.rule_code == "material_safety_claim"
    ]
    assert len(material_issues) == 4
    assert len({issue.id for issue in material_issues}) == 4
    assert all(issue.severity == "blocking" for issue in material_issues)


def test_review_does_not_treat_plain_food_contact_noun_as_safety_claim() -> None:
    """仅描述接触食品的容器用途、没有食品级或安全宣称时不应触发本条规则."""
    content = make_content()
    content.draft.description.text = "A stainless steel container for food contact use."

    report = review_listing(content)

    assert all(finding.code != "material_safety_claim" for finding in report.risk_findings)
