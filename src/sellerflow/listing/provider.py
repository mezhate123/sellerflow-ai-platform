"""调用大模型服务生成结构化上架草稿的适配层."""

import json
from typing import Protocol, Self

import httpx
from pydantic import BaseModel, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from sellerflow.listing.errors import (
    AIProviderNotConfiguredError,
    AIProviderRequestError,
    InvalidAIResponseError,
)
from sellerflow.listing.models import GeneratedListingContent, ProductSource
from sellerflow.listing.prompts import SYSTEM_PROMPT, build_user_prompt


class ListingGenerator(Protocol):
    """上架草稿服务依赖的生成器接口, 便于替换模型或在测试中使用模拟实现."""

    @property
    def model_name(self) -> str:
        """返回用于审计和响应展示的模型名称."""
        ...

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """根据商品资料生成尚未做原文核对的结构化草稿."""
        ...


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
