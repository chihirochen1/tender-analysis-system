"""LLM Port Protocol — the only interface this module depends on for LLM calls."""
from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class LLMPort(Protocol):
    """Minimal interface for LLM text generation.

    Implementations:
    - AnthropicLLMPort  (standalone use, direct Anthropic SDK)
    - MainRepoLLMPort   (integration use, wraps core.llm_client.llm)
    """

    async def acreate(
        self,
        messages: list[dict],
        system: str,
        max_tokens: int = 8000,
    ) -> str:
        """Send messages and return the response text."""
        ...
