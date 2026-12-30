"""AI 上架草稿的输入、输出和内部校验模型."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TargetMarketplace = Literal["amazon_us"]


class ProductSource(BaseModel):
    """运营人员或上游系统提交的商品原始资料."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sku: str = Field(min_length=1, max_length=100)
    product_name: str = Field(min_length=1, max_length=500)
    source_text: str = Field(min_length=1, max_length=20_000)
    target_marketplace: TargetMarketplace = "amazon_us"


class ListingFact(BaseModel):
    """从商品原始资料中提取的一条事实及其原文依据."""

    # 模型输出必须严格符合约定结构, 多余字段或前后空白由这里统一拦截和清理.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # 字段名统一使用小写蛇形命名, 例如 brand、material、package_contents.
    field: str = Field(min_length=1, max_length=40, pattern=r"^[a-z][a-z0-9_]*$")
    value: str = Field(min_length=1, max_length=500)
    # evidence 必须能在原始资料中逐字匹配, 用于阻止模型凭空编造商品参数.
    evidence: str = Field(min_length=1, max_length=1_000)


class GroundedText(BaseModel):
    """一段带有事实依据引用的草稿文案."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=4_000)
    # 这里只记录 ListingFact.field 的名称, 服务会检查它们确实存在.
    source_fields: list[str] = Field(min_length=1, max_length=20)


class DraftAttribute(BaseModel):
    """模型建议填写到商品页面结构化属性中的一项内容."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=500)
    source_fields: list[str] = Field(min_length=1, max_length=20)


class ListingDraft(BaseModel):
    """等待人工审核的 AI 上架草稿内容."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: GroundedText
    # 最多生成五条卖点; 资料不足时允许少于五条, 避免为了凑数编造信息.
    key_points: list[GroundedText] = Field(min_length=1, max_length=5)
    description: GroundedText
    # 搜索词属于关键词建议, 不要求像参数事实一样逐条给出原文引用.
    search_terms: list[str] = Field(min_length=1, max_length=30)
    attributes: list[DraftAttribute] = Field(default_factory=list[DraftAttribute], max_length=30)


class GeneratedListingContent(BaseModel):
    """模型返回内容通过格式校验后的结果, 尚未完成原文依据核对."""

    facts: list[ListingFact] = Field(min_length=1, max_length=50)
    draft: ListingDraft


class ReviewFinding(BaseModel):
    """确定性检查规则发现的一条疑似风险文案."""

    code: str
    phrase: str
    section: str
    message: str


class ReviewReport(BaseModel):
    """随草稿一起返回的检查报告."""

    missing_fields: list[str]
    risk_findings: list[ReviewFinding]
    # 第一版永远要求人工审核, 不提供自动通过或自动上架状态.
    requires_human_review: Literal[True] = True


class ListingDraftResponse(BaseModel):
    """上架草稿接口返回给调用方的完整结果."""

    sku: str
    target_marketplace: TargetMarketplace
    status: Literal["needs_review"] = "needs_review"
    generator_model: str
    facts: list[ListingFact]
    draft: ListingDraft
    review: ReviewReport
