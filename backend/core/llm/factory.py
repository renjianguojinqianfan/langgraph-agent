"""Build an LLM client for a persisted provider protocol (D-35)."""

from __future__ import annotations

from typing import Any

from .anthropic_native import AnthropicClient
from .client import LLMClient
from .protocols import (
    PROTOCOL_ANTHROPIC,
    PROTOCOL_OPENAI,
    SUPPORTED_PROTOCOLS,
)


def build_llm_client(
    *,
    protocol: str,
    base_url: str,
    model: str,
    key: str,
    timeout: float | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    thinking: bool | None = None,
    reasoning_effort: str | None = None,
    transport: Any = None,
) -> LLMClient:
    """Build the client for `protocol`; unknown protocols fail readably."""
    if protocol == PROTOCOL_ANTHROPIC:
        return AnthropicClient(
            base_url,
            key,
            model,
            timeout,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
            transport=transport,
        )
    if protocol == PROTOCOL_OPENAI:
        # Lazy import: `openai_compat` imports this factory in its seed path.
        from .openai_compat import OpenAICompatibleClient

        return OpenAICompatibleClient(
            base_url,
            key,
            model,
            timeout=timeout,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
            transport=transport,
        )
    raise ValueError(
        f"不支持的协议：{protocol!r}；可选：{', '.join(SUPPORTED_PROTOCOLS)}"
    )
