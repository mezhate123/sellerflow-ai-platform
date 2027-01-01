"""调用大模型服务生成结构化上架草稿的适配层."""

import json
import re
import unicodedata
from typing import Protocol, Self

import httpx
from pydantic import BaseModel, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from sellerflow.listing.errors import (
    AIProviderNotConfiguredError,
    AIProviderRequestError,
    InvalidAIResponseError,
)
from sellerflow.listing.models import (
    DraftAttribute,
    GeneratedListingContent,
    GroundedText,
    ListingDraft,
    ListingFact,
    ProductSource,
)
from sellerflow.listing.prompts import SYSTEM_PROMPT, build_user_prompt
from sellerflow.listing.review import review_listing

LOCAL_MODEL_NAME = "local-deterministic-demo"

_LOCAL_KEY_VALUE = re.compile(r"^(?P<label>[^:=\uff1a]{1,40}?)\s*[:=\uff1a]\s*(?P<value>.+)$")
_LOCAL_LABEL_SEPARATOR = re.compile(r"[\s_-]+")
_LOCAL_WHITESPACE = re.compile(r"\s+")
_LOCAL_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")

# 只识别能够稳定映射到审核口径的结构化标签, 其他行一律视为不可用于草稿的原文.
_LOCAL_FIELD_ALIASES: dict[str, str] = {
    "品牌": "brand",
    "brand": "brand",
    "材质": "material",
    "material": "material",
    "materials": "material",
    "颜色": "color",
    "colour": "color",
    "color": "color",
    "容量": "capacity",
    "capacity": "capacity",
    "volume": "capacity",
    "尺寸": "dimensions",
    "size": "dimensions",
    "dimensions": "dimensions",
    "dimension": "dimensions",
    "product dimensions": "dimensions",
    "净重": "weight",
    "重量": "weight",
    "weight": "weight",
    "item weight": "weight",
    "package weight": "weight",
    "包装清单": "package_contents",
    "包装内容": "package_contents",
    "package contents": "package_contents",
    "box contents": "package_contents",
    "included components": "package_contents",
    "型号": "model_number",
    "型号编号": "model_number",
    "model": "model_number",
    "model number": "model_number",
    "model no": "model_number",
    "item model number": "model_number",
    "类别": "category",
    "类目": "category",
    "category": "category",
    "认证": "certifications",
    "认证资料": "certifications",
    "certification": "certifications",
    "certifications": "certifications",
    "保修": "warranty",
    "保修期": "warranty",
    "warranty": "warranty",
    "产地": "origin",
    "原产地": "origin",
    "origin": "origin",
    "country of origin": "origin",
    "保养说明": "care_instructions",
    "care": "care_instructions",
    "care instructions": "care_instructions",
    "目标受众": "target_audience",
    "target audience": "target_audience",
    "功能": "features",
    "特点": "features",
    "结构特点": "features",
    "feature": "features",
    "features": "features",
    "保温时长": "insulation_duration",
    "insulation duration": "insulation_duration",
}

_LOCAL_FIELD_ORDER: tuple[str, ...] = (
    "brand",
    "model_number",
    "category",
    "material",
    "color",
    "capacity",
    "dimensions",
    "weight",
    "package_contents",
    "features",
    "insulation_duration",
    "certifications",
    "warranty",
    "care_instructions",
    "origin",
    "target_audience",
)

_LOCAL_FIELD_LABELS: dict[str, str] = {
    "brand": "Brand",
    "model_number": "Model",
    "category": "Category",
    "material": "Material",
    "color": "Color",
    "capacity": "Capacity",
    "dimensions": "Dimensions",
    "weight": "Weight",
    "package_contents": "Package contents",
    "features": "Features",
    "insulation_duration": "Insulation duration",
    "certifications": "Certification information",
    "warranty": "Warranty",
    "care_instructions": "Care instructions",
    "origin": "Country of origin",
    "target_audience": "Target audience",
}

_LOCAL_MISSING_MARKERS: tuple[str, ...] = (
    "未提供",
    "尚未提供",
    "未确认",
    "待确认",
    "not provided",
    "not available",
    "not confirmed",
    "unknown",
    "tbd",
    "n/a",
)


class ListingGenerator(Protocol):
    """上架草稿服务依赖的生成器接口, 便于替换模型或在测试中使用模拟实现."""

    @property
    def model_name(self) -> str:
        """返回用于审计和响应展示的模型名称."""
        ...

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """根据商品资料生成尚未做原文核对的结构化草稿."""
        ...


class LocalListingGenerator:
    """不读取任何模型配置的本地确定性演示生成器.

    该生成器只接受结构化商品字段, 输出英文页面骨架和逐字可核验的事实依据,
    不访问网络、不读取环境变量, 也不冒充真实模型质量. 它用于无凭据时跑通
    审核、人工批准和平台协议模拟闭环, 生成结果仍必须经过统一审核门禁.
    """

    @property
    def model_name(self) -> str:
        """返回明确标识本地实现而非真实模型的固定名称."""
        return LOCAL_MODEL_NAME

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """从商品名称和受支持的结构化字段构造可核验的英文草稿."""
        facts = _extract_local_facts(source)
        # 风险词可能来自原文事实; 一旦命中确定性规则, 使用不重复原文的中性骨架,
        # 避免本地演示把未经核验的宣传语带入待批准草稿.
        candidate = _build_local_content(source, facts)
        if review_listing(candidate).risk_findings:
            return _build_safe_local_content(facts)
        return candidate


def _normalize_local_label(value: str) -> str:
    """统一全半角、大小写和分隔符, 让中英文结构化标签稳定映射."""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return _LOCAL_LABEL_SEPARATOR.sub(" ", normalized).strip()


def _compact_local_text(value: str) -> str:
    """压缩展示文案中的空白, 不改变事实值和原始依据."""
    return _LOCAL_WHITESPACE.sub(" ", value).strip()


def _shorten_local_text(value: str, limit: int) -> str:
    """限制草稿展示片段长度, 避免外部长文本挤占结构化字段预算."""
    compact = _compact_local_text(value)
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."


def _looks_like_missing_value(value: str) -> bool:
    """识别明确的缺失或待确认描述, 防止把缺口包装成商品事实."""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return any(marker in normalized for marker in _LOCAL_MISSING_MARKERS)


def _extract_local_facts(source: ProductSource) -> list[ListingFact]:
    """只提取受支持且非缺失的字段, 并保留可直接核对的原始行作为依据."""
    facts = [
        ListingFact(
            field="product_name",
            value=source.product_name,
            evidence=source.product_name,
        )
    ]
    seen_fields = {"product_name"}
    for raw_line in source.source_text.splitlines():
        evidence = raw_line.strip()
        # 超过依据上限的文本无法完整保存, 不能只截取片段冒充逐字依据.
        if not evidence or len(evidence) > 1_000:
            continue
        match = _LOCAL_KEY_VALUE.fullmatch(evidence)
        if match is None:
            continue
        field = _LOCAL_FIELD_ALIASES.get(_normalize_local_label(match.group("label")))
        if field is None or field in seen_fields:
            continue
        value = match.group("value").strip()
        if not value or len(value) > 500 or _looks_like_missing_value(value):
            continue
        seen_fields.add(field)
        facts.append(ListingFact(field=field, value=value, evidence=evidence))
    return facts


def _is_english_product_name(value: str) -> bool:
    """判断商品名称能否直接作为英文标题, 避免把中文原文原样当作英文文案."""
    compact = _compact_local_text(value)
    return (
        bool(compact)
        and len(compact) <= 200
        and _LOCAL_CJK.search(compact) is None
        and compact.isprintable()
    )


def _build_local_content(
    source: ProductSource,
    facts: list[ListingFact],
) -> GeneratedListingContent:
    """按事实字段构造可读的英文骨架, 并将事实值原样用于属性."""
    by_field = {fact.field: fact for fact in facts}
    ordered_fields = [
        field for field in _LOCAL_FIELD_ORDER if field in by_field and field != "product_name"
    ]

    if _is_english_product_name(source.product_name):
        title_text = _compact_local_text(source.product_name)
        title_fields = ["product_name"]
    else:
        title_fields = [
            field
            for field in ("brand", "capacity", "model_number", "color", "material", "category")
            if field in by_field
        ][:4]
        title_parts = [_shorten_local_text(by_field[field].value, 80) for field in title_fields]
        if title_parts:
            title_text = " ".join([*title_parts, "Product"])
        else:
            title_text = "Product Listing Draft"
            title_fields = ["product_name"]

    key_points = [
        GroundedText(
            text=f"{_LOCAL_FIELD_LABELS[field]}: {_shorten_local_text(by_field[field].value, 160)}",
            source_fields=[field],
        )
        for field in ordered_fields[:5]
    ]
    if not key_points:
        key_points = [
            GroundedText(
                text="Submitted product facts are ready for human review.",
                source_fields=["product_name"],
            )
        ]

    description_fields = ["product_name", *ordered_fields]
    # 事实字段最多十七项, 满足来源引用上限; 通用描述不重复可能敏感或冗长的原文.
    description = GroundedText(
        text=(
            "This listing draft was assembled from submitted product facts for human review. "
            "Confirm all details and omitted requirements before approval."
        ),
        source_fields=description_fields[:20],
    )

    search_terms: list[str] = []
    if _is_english_product_name(source.product_name):
        search_terms.append(_shorten_local_text(source.product_name, 120).casefold())
    search_terms.append("product")
    search_terms.extend(
        _LOCAL_FIELD_LABELS[field].casefold()
        for field in ordered_fields
        if field in _LOCAL_FIELD_LABELS
    )
    # 去重后保持首次出现顺序, 既确定又不会生成重复搜索词.
    unique_terms = list(dict.fromkeys(search_terms))[:30]

    attributes = [
        DraftAttribute(
            name=field,
            value=by_field[field].value,
            source_fields=[field],
        )
        for field in ordered_fields[:30]
    ]

    return GeneratedListingContent(
        facts=facts,
        draft=ListingDraft(
            title=GroundedText(text=title_text, source_fields=title_fields),
            key_points=key_points,
            description=description,
            search_terms=unique_terms,
            attributes=attributes,
        ),
    )


def _build_safe_local_content(facts: list[ListingFact]) -> GeneratedListingContent:
    """构造不重复外部原文的中性英文草稿, 用于隔离命中风险规则的字段值."""
    return GeneratedListingContent(
        facts=facts,
        draft=ListingDraft(
            title=GroundedText(text="Product Listing Draft", source_fields=["product_name"]),
            key_points=[
                GroundedText(
                    text="Submitted product facts are ready for human review.",
                    source_fields=["product_name"],
                )
            ],
            description=GroundedText(
                text=(
                    "This listing draft was assembled locally from submitted product facts "
                    "for human review."
                ),
                source_fields=["product_name"],
            ),
            search_terms=["product draft"],
            attributes=[],
        ),
    )


class DeepSeekSettings(BaseSettings):
    """DeepSeek 对话接口的运行配置, 从环境变量或本地 .env 读取."""

    model_config = SettingsConfigDict(
        env_prefix="DEEPSEEK_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    api_key: SecretStr | None = None
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    timeout_seconds: float = Field(default=90.0, gt=0, le=300)
    max_tokens: int = Field(default=4_000, ge=512, le=16_384)


class _ChatMessage(BaseModel):
    """模型响应中的消息体, 第一版只关心最终文本内容."""

    content: str | None = None


class _ChatChoice(BaseModel):
    """模型响应中的一个候选结果."""

    message: _ChatMessage


class _ChatCompletion(BaseModel):
    """用于校验模型 HTTP 响应的最小外层结构."""

    choices: list[_ChatChoice]


class DeepSeekListingGenerator:
    """通过 DeepSeek 的 OpenAI 兼容接口生成结构化上架草稿."""

    def __init__(
        self,
        settings: DeepSeekSettings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport

    @classmethod
    def from_environment(cls) -> Self:
        """从环境变量或本地 .env 文件加载模型配置."""
        return cls(DeepSeekSettings())

    @property
    def model_name(self) -> str:
        """返回当前配置的模型名称."""
        return self._settings.model

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """请求模型输出 JSON 草稿, 并校验返回内容和数据结构."""
        # 缺少密钥时明确报未配置, 由接口层映射为 HTTP 503, 避免误报为模型故障.
        if self._settings.api_key is None or not self._settings.api_key.get_secret_value().strip():
            raise AIProviderNotConfiguredError("AI 服务未配置: 请在环境中设置 DEEPSEEK_API_KEY")

        # response_format 强制 JSON 输出; 关闭思考模式以降低首版任务的延迟和费用.
        payload: dict[str, object] = {
            "model": self._settings.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_user_prompt(source)},
            ],
            "response_format": {"type": "json_object"},
            "thinking": {"type": "disabled"},
            "temperature": 0.2,
            "max_tokens": self._settings.max_tokens,
            "stream": False,
        }
        headers = {
            # 密钥只放在请求头中, 不写入日志、异常信息或接口响应.
            "Authorization": f"Bearer {self._settings.api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }
        url = f"{self._settings.base_url.rstrip('/')}/chat/completions"

        try:
            # 每次请求创建独立客户端, 测试可注入 MockTransport 拦截网络调用.
            async with httpx.AsyncClient(
                timeout=self._settings.timeout_seconds,
                transport=self._transport,
            ) as client:
                response = await client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            # 上游异常统一转换为业务异常, 不把底层网络细节直接暴露给调用方.
            raise AIProviderRequestError("AI 服务响应超时, 请稍后重试") from exc
        except httpx.HTTPError as exc:
            raise AIProviderRequestError("无法连接 AI 服务, 请稍后重试") from exc

        if response.status_code >= 400:
            # 只返回状态码, 不把第三方错误正文原样透传, 防止泄露请求信息.
            raise AIProviderRequestError(f"AI 服务返回错误 (HTTP {response.status_code})")

        try:
            completion = _ChatCompletion.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise InvalidAIResponseError("AI 服务返回了无法解析的响应") from exc

        if not completion.choices or completion.choices[0].message.content is None:
            raise InvalidAIResponseError("AI 服务没有返回生成内容")
        content = completion.choices[0].message.content.strip()
        if not content:
            raise InvalidAIResponseError("AI 服务返回了空内容")

        # 模型消息中的 content 仍是字符串, 需要再次解析为 JSON 并做严格结构校验.
        try:
            parsed: object = json.loads(content)
        except json.JSONDecodeError as exc:
            raise InvalidAIResponseError("AI 返回内容不是有效的 JSON") from exc
        try:
            # 此时只验证结构和长度约束; 原文依据与字段引用由 review 模块继续核对.
            return GeneratedListingContent.model_validate(parsed)
        except ValidationError as exc:
            raise InvalidAIResponseError("AI 返回内容不符合约定的上架草稿格式") from exc
