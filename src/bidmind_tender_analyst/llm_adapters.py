"""LLM 适配器实现 —— 工厂模式管理多模型实例，统一实现 LLMPort 协议。

支持 Anthropic Claude 和 DeepSeek V4 Pro，通过 .env 文件中的 LLM_PROVIDER 一键切换。
所有适配器均为纯异步实现，严格遵循 llm_port.LLMPort 协议接口。
"""
from __future__ import annotations

import os
from typing import TYPE_CHECKING

# ── 依赖缺失容错 ──────────────────────────────────────────────────────────────
# 各 SDK 为可选依赖，仅在对应提供商被使用时才需要安装。
# 此处声明 _has_xxx 标记，适配器初始化时再做具体检查并给出友好提示。

_has_anthropic: bool = False
_has_openai: bool = False

try:
    import anthropic  # noqa: F401
    _has_anthropic = True
except ImportError:
    pass

try:
    import openai  # noqa: F401
    _has_openai = True
except ImportError:
    pass


# ── Anthropic 适配器（异步实现）────────────────────────────────────────────────

class AnthropicLLMPort:
    """Anthropic Claude 异步适配器，实现 LLMPort 协议。

    使用 AsyncAnthropic 客户端进行纯异步调用，temperature 固定为 0.7，关闭流式输出。
    通过 AsyncAnthropic 直接返回完整响应文本。
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = "claude-sonnet-4-6-20250514",
        temperature: float = 0.7,
        timeout: int = 120,
    ):
        if not _has_anthropic:
            raise ImportError(
                "使用 AnthropicLLMPort 需要安装 anthropic SDK，请执行："
                "pip install anthropic"
            )
        from anthropic import AsyncAnthropic

        self._client = AsyncAnthropic(
            api_key=api_key or os.environ.get("ANTHROPIC_API_KEY"),
            base_url=base_url or os.environ.get("ANTHROPIC_BASE_URL"),
            timeout=float(timeout),
        )
        self._model = model
        self._temperature = temperature

    async def acreate(
        self,
        messages: list[dict],
        system: str,
        max_tokens: int = 8000,
    ) -> str:
        """异步调用 Anthropic Claude API，返回响应文本。

        Args:
            messages: 消息列表，格式 [{"role": "user", "content": "..."}]
            system: 系统提示词
            max_tokens: 最大输出 token 数

        Returns:
            LLM 响应文本字符串
        """
        try:
            response = await self._client.messages.create(
                model=self._model,
                system=system,
                messages=messages,
                max_tokens=max_tokens,
                temperature=self._temperature,
            )
            # 提取第一个文本块的内容
            if response.content and len(response.content) > 0:
                return response.content[0].text.strip()
            return ""
        except Exception as e:
            raise RuntimeError(f"Anthropic API 调用失败: {e}") from e


# ── DeepSeek 适配器（异步实现）─────────────────────────────────────────────────

class DeepSeekLLMPort:
    """DeepSeek V4 Pro 异步适配器，实现 LLMPort 协议。

    使用 AsyncOpenAI 客户端对接 DeepSeek API（兼容 OpenAI 协议）。
    DeepSeek 不支持独立的 system 参数，故将 system 拼入 messages 头部。
    temperature 固定为 0.7，关闭流式输出。
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-chat",
        temperature: float = 0.7,
        timeout: int = 180,
    ):
        if not _has_openai:
            raise ImportError(
                "使用 DeepSeekLLMPort 需要安装 openai SDK，请执行："
                "pip install openai"
            )
        from openai import AsyncOpenAI

        # 取最终的 api_key（优先传入参数，否则读环境变量）
        _final_key = api_key or os.environ.get("DEEPSEEK_API_KEY", "")
        # API Key 必须是纯 ASCII，否则 HTTP Header 会触发编码错误
        if _final_key and not _final_key.isascii():
            raise ValueError(
                f"DEEPSEEK_API_KEY 包含非 ASCII 字符（如中文），"
                f"请检查 .env 中的 DEEPSEEK_API_KEY 是否为有效密钥。"
                f"当前值前10字符: {_final_key[:10]}..."
            )

        self._client = AsyncOpenAI(
            api_key=_final_key,
            base_url=base_url or os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            timeout=float(timeout),
        )
        self._model = model
        self._temperature = temperature

    async def acreate(
        self,
        messages: list[dict],
        system: str,
        max_tokens: int = 8000,
    ) -> str:
        """异步调用 DeepSeek API，返回响应文本。

        DeepSeek 兼容 OpenAI 协议，但不支持独立的 system 参数，
        因此将 system 提示词作为 role="system" 的消息插入 messages 列表头部。

        Args:
            messages: 消息列表，格式 [{"role": "user", "content": "..."}]
            system: 系统提示词（将拼接为 system 角色消息）
            max_tokens: 最大输出 token 数

        Returns:
            LLM 响应文本字符串
        """
        # DeepSeek 不支持独立 system 参数，拼接进 messages 头部
        full_messages: list[dict] = []
        if system:
            full_messages.append({"role": "system", "content": system})
        full_messages.extend(messages)

        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=full_messages,
                max_tokens=max_tokens,
                temperature=self._temperature,
                stream=False,
            )
            # 提取 assistant 返回的文本内容
            if response.choices and len(response.choices) > 0:
                content = response.choices[0].message.content
                return content.strip() if content else ""
            return ""
        except Exception as e:
            raise RuntimeError(f"DeepSeek API 调用失败: {e}") from e


# ── 工厂函数 ──────────────────────────────────────────────────────────────────

def create_llm_port(
    provider: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    timeout: int | None = None,
):
    """根据提供商名称创建对应的 LLM 适配器实例。

    优先使用传入参数，未传入时回退到环境变量。
    通过 .env 中 LLM_PROVIDER 字段即可切换模型，无需修改代码。

    Args:
        provider: 模型提供商，可选 "anthropic" / "deepseek"，
                  默认读取环境变量 LLM_PROVIDER
        api_key: API 密钥，默认从对应提供商环境变量读取
        model: 模型名称，默认从对应提供商环境变量读取
        base_url: API 接口地址，默认从对应提供商环境变量读取
        timeout: 请求超时（秒），默认从对应提供商环境变量读取

    Returns:
        实现 LLMPort 协议的适配器实例

    Raises:
        ValueError: 当 provider 为不支持的值时抛出
    """
    provider = provider or os.environ.get("LLM_PROVIDER", "anthropic")

    if provider == "anthropic":
        api_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        model = model or os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6-20250514")
        base_url = base_url or os.environ.get("ANTHROPIC_BASE_URL")
        timeout = timeout or int(os.environ.get("ANTHROPIC_TIMEOUT", "120"))
        return AnthropicLLMPort(
            api_key=api_key,
            base_url=base_url,
            model=model,
            timeout=timeout,
        )

    elif provider == "deepseek":
        api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
        model = model or os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
        base_url = base_url or os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
        timeout = timeout or int(os.environ.get("DEEPSEEK_TIMEOUT", "180"))
        return DeepSeekLLMPort(
            api_key=api_key,
            base_url=base_url,
            model=model,
            timeout=timeout,
        )

    else:
        raise ValueError(
            f"不支持的 LLM 提供商: '{provider}'，"
            f"可选值: anthropic / deepseek。"
            f"请检查 .env 中 LLM_PROVIDER 配置。"
        )


# ── 保留 MainRepoLLMPort 以兼容原有主仓库集成场景 ──────────────────────────────

class MainRepoLLMPort:
    """集成适配器 —— 包装主仓库 core.llm_client.llm 单例。

    保留 token 监控、压缩和去重等主仓库能力。
    当模块在主仓库流水线中运行时使用。
    """

    def __init__(self, llm_singleton=None):
        if llm_singleton is None:
            from core.llm_client import llm as _llm
            llm_singleton = _llm
        self._llm = llm_singleton

    async def acreate(
        self,
        messages: list[dict],
        system: str,
        max_tokens: int = 8000,
    ) -> str:
        import asyncio
        import contextvars as _cv
        loop = asyncio.get_event_loop()
        _ctx_copy = _cv.copy_context()
        resp = await loop.run_in_executor(
            None,
            lambda: _ctx_copy.run(
                self._llm.create,
                max_tokens=max_tokens,
                system=system,
                messages=messages,
            ),
        )
        return resp.content[0].text.strip() if resp.content else ""
