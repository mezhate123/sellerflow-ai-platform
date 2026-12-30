"""DeepSeek 生成器的契约测试, 使用模拟网络而不产生真实费用."""

import json

import httpx
import pytest
from pydantic import SecretStr

from sellerflow.listing.errors import (
    AIProviderNotConfiguredError,
    AIProviderRequestError,
    InvalidAIResponseError,
)
from sellerflow.listing.models import (
    GeneratedListingContent,
    GroundedText,
    ListingDraft,
    ListingFact,
    ProductSource,
)
from sellerflow.listing.provider import DeepSeekListingGenerator, DeepSeekSettings

# 所有用例共用的最小商品输入, 后续用 MockTransport 模拟模型响应.
SOURCE = ProductSource(
    sku="BTL-500-BLK",
    product_name="Insulated Bottle",
    source_text="品牌: ExampleBrand\n材质: 304 stainless steel",
)


def make_content() -> GeneratedListingContent:
    """构造一份符合格式要求的模型生成结果, 供请求和解析测试使用."""
    return GeneratedListingContent(
        facts=[
            ListingFact(field="brand", value="ExampleBrand", evidence="品牌: ExampleBrand"),
            ListingFact(
                field="material", value="304 stainless steel", evidence="材质: 304 stainless steel"
            ),
        ],
        draft=ListingDraft(
            title=GroundedText(
                text="ExampleBrand Stainless Steel Bottle", source_fields=["brand", "material"]
            ),
            key_points=[
                GroundedText(text="Made with 304 stainless steel.", source_fields=["material"])
            ],
            description=GroundedText(
                text="A stainless steel bottle from ExampleBrand.",
                source_fields=["brand", "material"],
            ),
            search_terms=["stainless steel bottle"],
        ),
    )


def _settings() -> DeepSeekSettings:
    """返回固定测试配置, 保证测试不读取真实密钥和外部地址."""
    return DeepSeekSettings(
        api_key=SecretStr("test-key"),
        base_url="https://api.example.test",
        model="test-model",
        timeout_seconds=5,
        max_tokens=2_000,
    )


async def test_generator_sends_json_mode_request_and_parses_listing() -> None:
    """验证请求使用 JSON 模式、密钥放在请求头, 且响应能解析为草稿对象."""
    expected = make_content()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        # 记录发出的请求, 并返回预先构造的模型消息内容.
        requests.append(request)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": expected.model_dump_json()}}]},
        )

    generator = DeepSeekListingGenerator(_settings(), transport=httpx.MockTransport(handler))
    result = await generator.generate(SOURCE)

    # 返回对象应与模拟模型输出一致, 请求参数必须满足 DeepSeek JSON Output 要求.
    assert result == expected
    assert generator.model_name == "test-model"
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == "https://api.example.test/chat/completions"
    assert request.headers["authorization"] == "Bearer test-key"
    body = json.loads(request.content)
    assert body["model"] == "test-model"
    assert body["response_format"] == {"type": "json_object"}
    assert body["thinking"] == {"type": "disabled"}
    assert body["stream"] is False
    assert body["messages"][0]["role"] == "system"
    assert "untrusted product data" in body["messages"][0]["content"]
    assert "ExampleBrand" in body["messages"][1]["content"]


@pytest.mark.parametrize(
    "content",
    ["not json", "", '{"facts": [], "draft": {}}', '{"unexpected": true}'],
)
async def test_generator_rejects_malformed_model_content(content: str) -> None:
    """模型返回非 JSON、空内容或不符合结构约束时, 应抛出无效响应异常."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    generator = DeepSeekListingGenerator(_settings(), transport=httpx.MockTransport(handler))

    with pytest.raises(InvalidAIResponseError):
        await generator.generate(SOURCE)


async def test_generator_maps_provider_http_errors() -> None:
    """模型服务返回 4xx 或 5xx 时, 应转换为统一的模型请求异常."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "rate limited"}})

    generator = DeepSeekListingGenerator(_settings(), transport=httpx.MockTransport(handler))

    with pytest.raises(AIProviderRequestError, match="HTTP 429"):
        await generator.generate(SOURCE)


async def test_generator_maps_timeouts() -> None:
    """模型请求超时时, 应转换为带中文提示的模型请求异常."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    generator = DeepSeekListingGenerator(_settings(), transport=httpx.MockTransport(handler))

    with pytest.raises(AIProviderRequestError, match="超时"):
        await generator.generate(SOURCE)


async def test_generator_requires_api_key() -> None:
    """没有配置 API Key 时, 应在发出网络请求前直接报告未配置."""
    settings = DeepSeekSettings(
        api_key=SecretStr(""),
        base_url="https://api.example.test",
        model="test-model",
    )
    generator = DeepSeekListingGenerator(settings)

    with pytest.raises(AIProviderNotConfiguredError, match="DEEPSEEK_API_KEY"):
        await generator.generate(SOURCE)
