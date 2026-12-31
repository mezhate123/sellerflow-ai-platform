"""上架草稿的原文依据核对与确定性检查规则."""

import re
import unicodedata

from sellerflow.listing.errors import InvalidAIResponseError
from sellerflow.listing.models import (
    GeneratedListingContent,
    GroundedText,
    ProductSource,
    ReviewFinding,
    ReviewIssue,
    ReviewReport,
)

_RISK_METADATA: dict[str, tuple[str, str]] = {
    "absolute_superlative": ("warning", "删除最高级或排名表达, 改为可核验的客观描述。"),
    "unconditional_guarantee": ("blocking", "删除无条件保证; 如有测试依据, 记录风险接受理由。"),
    "health_or_safety_claim": ("blocking", "补充认证或测试依据; 缺少依据时删除医疗和安全宣称。"),
    "environmental_claim": ("warning", "补充认证依据, 或改为不夸大的材质描述。"),
    "durability_claim": ("warning", "只保留有测试依据的耐用性描述并记录核验结论。"),
    "material_safety_claim": (
        "blocking",
        "补充检测报告或其他可验证的书面依据; 依据不足时删除食品级、食品接触或 BPA-free 等宣称。",
    ),
}

_FIELD_SUGGESTIONS: dict[str, str] = {
    "brand": "补充可核对的品牌信息。",
    "material": "补充具体材质, 避免只写通用词。",
    "dimensions": "补充尺寸或明确记录该商品不适用。",
    "weight": "补充商品重量或包装重量。",
    "package_contents": "补充包装清单, 避免消费者误解包含的配件。",
}

# 第一版通用完整性检查的核心字段; 是否属于必填项最终仍由目标平台和类目决定.
CORE_FIELDS: tuple[str, ...] = ("brand", "material", "dimensions", "weight", "package_contents")

_WHITESPACE = re.compile(r"\s+")
# 每条规则包含: 规则编码、匹配表达式、返回给审核人员的提示.
# 这些规则只提示人工核对, 不直接判定商品违规, 也不替代平台官方合规审核.
_RISK_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "absolute_superlative",
        re.compile(r"(?:\bbest\b|\bnumber\s+one\b|#\s*1\b|\btop[- ]rated\b)", re.IGNORECASE),
        "含有绝对化或排名类用语, 需要人工确认依据和平台规则。",
    ),
    (
        "unconditional_guarantee",
        re.compile(
            r"(?:\bguaranteed?\b|\b100\s*%|\brisk[- ]free\b|\blifetime\s+warranty\b"
            r"|\bnever\s+leaks?\b|\bperfect(?:ly)?\b)",
            re.IGNORECASE,
        ),
        "含有保证或绝对化承诺, 需要人工确认是否有证据支持。",
    ),
    (
        "health_or_safety_claim",
        re.compile(
            r"\b(?:cures?|treats?|prevents?\s+disease|medical[- ]grade|fda[- ]approved"
            r"|antibacterial|antimicrobial)\b",
            re.IGNORECASE,
        ),
        "含有健康、医疗或安全相关宣称, 需要人工确认依据和平台要求。",
    ),
    (
        "environmental_claim",
        re.compile(
            r"\b(?:biodegradable|eco[- ]friendly|100%\s+recyclable|zero\s+waste"
            r"|carbon[- ]neutral)\b",
            re.IGNORECASE,
        ),
        "含有环保相关宣称, 需要人工确认证据和平台要求。",
    ),
    (
        "durability_claim",
        re.compile(
            r"\b(?:waterproof|unbreakable|indestructible|leak[- ]proof|shatterproof)\b",
            re.IGNORECASE,
        ),
        "含有防水、防漏或耐用类宣称, 需要人工确认是否有测试依据。",
    ),
    (
        "material_safety_claim",
        re.compile(
            r"\b(?:food[- ]grade|food[- ]safe|food[- ]contact[- ]safe|bpa[- ]free"
            r"|lfgb(?:[- ]certified)?)\b",
            re.IGNORECASE,
        ),
        "含有食品接触或材质安全宣称, 需要可验证的检测或合规文件支撑。",
    ),
)


def _normalize_for_matching(value: str) -> str:
    """统一全半角、大小写和空白, 避免排版差异导致原文依据误判."""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return _WHITESPACE.sub(" ", normalized).strip()


def validate_grounding(source: ProductSource, generated: GeneratedListingContent) -> None:
    """核验每条事实都有原文依据, 且草稿只引用已提取的事实字段."""
    # 商品名称和原始资料都属于模型可见输入, 因此共同组成可核对文本.
    corpus = _normalize_for_matching(f"{source.product_name}\n{source.source_text}")
    for fact in generated.facts:
        # 模型的 evidence 必须能在输入中找到, 否则视为幻觉并拒绝整份草稿.
        if _normalize_for_matching(fact.evidence) not in corpus:
            raise InvalidAIResponseError(f"AI 为字段 {fact.field} 给出的依据无法在原始资料中核对")

    unknown_references = find_unknown_field_references(generated)
    if unknown_references:
        raise InvalidAIResponseError(
            "AI 草稿引用了不存在的商品事实: " + "; ".join(unknown_references)
        )


def _grounded_sections(generated: GeneratedListingContent) -> list[tuple[str, GroundedText]]:
    """按稳定的区域名称列出所有需要引用商品事实的文案."""
    draft = generated.draft
    return [
        ("title", draft.title),
        *[(f"key_points[{index}]", item) for index, item in enumerate(draft.key_points)],
        ("description", draft.description),
    ]


def _risk_sections(generated: GeneratedListingContent) -> list[tuple[str, str]]:
    """列出所有可能展示给买家的草稿文本, 避免只检查标题、卖点和描述而漏掉其他字段."""
    draft = generated.draft
    sections: list[tuple[str, str]] = [("title", draft.title.text)]
    sections.extend(
        (f"key_points[{index}]", point.text) for index, point in enumerate(draft.key_points)
    )
    sections.append(("description", draft.description.text))
    # 搜索词同样会展示并被平台索引, 所以不能只把它们当作无风险的关键词数据.
    sections.extend(
        (f"search_terms[{index}]", term) for index, term in enumerate(draft.search_terms)
    )
    # 属性名称和值都可能进入详情页; 合并成一个位置文本可保留属性序号并避免重复计数.
    sections.extend(
        (f"attributes[{index}]", f"{attribute.name}: {attribute.value}")
        for index, attribute in enumerate(draft.attributes)
    )
    return sections


def find_unknown_field_references(generated: GeneratedListingContent) -> list[str]:
    """返回草稿中引用了但未被提取的字段, 供模型校验和人工编辑共用."""
    available_fields = {fact.field for fact in generated.facts}
    problems: list[str] = []
    for section_name, section in _grounded_sections(generated):
        unknown = [field for field in section.source_fields if field not in available_fields]
        if unknown:
            problems.append(f"{section_name}: {', '.join(unknown)}")
    for attribute in generated.draft.attributes:
        unknown = [field for field in attribute.source_fields if field not in available_fields]
        if unknown:
            problems.append(f"attributes.{attribute.name}: {', '.join(unknown)}")
    return problems


def review_listing(generated: GeneratedListingContent) -> ReviewReport:
    """对已通过依据核对的草稿执行缺失字段和风险用语检查."""
    present_fields = {fact.field for fact in generated.facts}
    missing_fields = [field for field in CORE_FIELDS if field not in present_fields]
    issues = [
        ReviewIssue(
            id=f"missing:{field}",
            category="missing_field",
            rule_code="required_field",
            severity="warning",
            section="facts",
            message=f"缺少商品事实字段 {field}",
            suggestion=_FIELD_SUGGESTIONS.get(field, "补充资料或记录不适用理由。"),
        )
        for field in missing_fields
    ]

    sections = _risk_sections(generated)

    # 逐段扫描英文文案; 同一段出现多个风险表达时分别记录, 方便运营定位修改.
    findings: list[ReviewFinding] = []
    occurrences: dict[tuple[str, str], int] = {}
    for section_name, text in sections:
        for code, pattern, message in _RISK_RULES:
            for match in pattern.finditer(text):
                findings.append(
                    ReviewFinding(
                        code=code,
                        phrase=match.group(0),
                        section=section_name,
                        message=message,
                        severity="blocking" if _RISK_METADATA[code][0] == "blocking" else "warning",
                    )
                )
                occurrence = occurrences.get((code, section_name), 0) + 1
                occurrences[(code, section_name)] = occurrence
                severity, suggestion = _RISK_METADATA[code]
                issues.append(
                    ReviewIssue(
                        id=f"risk:{code}:{section_name}:{occurrence}",
                        category="risk_claim",
                        rule_code=code,
                        severity="blocking" if severity == "blocking" else "warning",
                        section=section_name,
                        excerpt=match.group(0),
                        message=message,
                        suggestion=suggestion,
                    )
                )

    return ReviewReport(missing_fields=missing_fields, risk_findings=findings, issues=issues)
