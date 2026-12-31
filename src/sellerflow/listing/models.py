"""AI 上架草稿的输入、输出和内部校验模型."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

TargetMarketplace = Literal["amazon_us"]


class ListingDataSource(StrEnum):
    """审核任务资料的真实来源, 用于隔离业务试用与内部规则验证."""

    REAL_TRIAL = "real_trial"
    CONSTRUCTED_SAMPLE = "constructed_sample"
    TEST = "test"
    # 迁移前已经存在的任务无法追认来源, 必须单独保留而不是默认算作真实试用.
    LEGACY_UNCLASSIFIED = "legacy_unclassified"


class ProductSource(BaseModel):
    """运营人员或上游系统提交的商品原始资料."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sku: str = Field(min_length=1, max_length=100)
    product_name: str = Field(min_length=1, max_length=500)
    source_text: str = Field(min_length=1, max_length=20_000)
    target_marketplace: TargetMarketplace = "amazon_us"
    # 未显式声明的调用默认按构造样例处理, 避免历史客户端意外污染真实试用指标.
    data_source: ListingDataSource = ListingDataSource.CONSTRUCTED_SAMPLE
    # 只有真实试用要求批次名, 用于把同一次真实商品试用聚合成可比较的样本集.
    trial_cohort: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_trial_cohort(self) -> Self:
        """真实试用必须填写批次, 内部样例和测试不得携带试用批次."""
        if self.data_source is ListingDataSource.REAL_TRIAL:
            if not self.trial_cohort:
                raise ValueError("真实试用任务必须填写试用批次")
        else:
            if self.trial_cohort:
                raise ValueError("只有真实试用任务可以填写试用批次")
            self.trial_cohort = None
        return self


class ListingSourceRequest(ProductSource):
    """新建任务的输入模型, 拒绝让客户端自行提交迁移前的历史未分类状态."""

    @model_validator(mode="after")
    def reject_legacy_source(self) -> Self:
        """历史未分类只能由数据库迁移写入, 新任务必须选择明确的真实或内部来源."""
        if self.data_source is ListingDataSource.LEGACY_UNCLASSIFIED:
            raise ValueError("新任务不能选择历史未分类来源")
        return self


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
    # 旧任务 JSON 没有严重级别时按警告兼容, 新规则会显式写入.
    severity: Literal["blocking", "warning"] = "warning"


class ReviewIssue(BaseModel):
    """可定位、可处理的一条审核问题, 供报告、审批门禁和操作界面共用."""

    id: str
    category: Literal["missing_field", "risk_claim"]
    rule_code: str
    severity: Literal["blocking", "warning"]
    section: str
    excerpt: str | None = None
    message: str
    suggestion: str


class IssueResolution(BaseModel):
    """审核人对当前草稿版本某条问题的明确处理结论."""

    issue_id: str
    version: int
    decision: Literal["accepted_risk", "not_applicable"]
    reason: str
    actor: str
    resolved_at: datetime


class ReviewReport(BaseModel):
    """随草稿一起返回的检查报告."""

    missing_fields: list[str]
    risk_findings: list[ReviewFinding]
    issues: list[ReviewIssue] = Field(default_factory=list[ReviewIssue])
    # 第一版永远要求人工审核, 不提供自动通过或自动上架状态.
    requires_human_review: Literal[True] = True

    @model_validator(mode="after")
    def derive_legacy_issues(self) -> Self:
        """兼容旧报告: 没有 issues 时把缺失字段和风险发现转换为统一问题."""
        if self.issues:
            return self
        issues: list[ReviewIssue] = []
        for field in self.missing_fields:
            issues.append(
                ReviewIssue(
                    id=f"missing:{field}",
                    category="missing_field",
                    rule_code="required_field",
                    severity="warning",
                    section="facts",
                    message=f"缺少商品事实字段 {field}",
                    suggestion="补充经过原文核对的资料, 或记录不适用理由。",
                )
            )
        for finding in self.risk_findings:
            severity: Literal["blocking", "warning"] = (
                "blocking"
                if finding.code
                in {"health_or_safety_claim", "unconditional_guarantee", "material_safety_claim"}
                else "warning"
            )
            issues.append(
                ReviewIssue(
                    id=f"risk:{finding.code}:{finding.section}",
                    category="risk_claim",
                    rule_code=finding.code,
                    severity=severity,
                    section=finding.section,
                    excerpt=finding.phrase,
                    message=finding.message,
                    suggestion="补充可核验依据, 或记录接受风险/不适用的理由。",
                )
            )
        self.issues = issues
        return self


class ListingDraftResponse(BaseModel):
    """上架草稿接口返回给调用方的完整结果."""

    sku: str
    target_marketplace: TargetMarketplace
    status: Literal["needs_review"] = "needs_review"
    generator_model: str
    facts: list[ListingFact]
    draft: ListingDraft
    review: ReviewReport
