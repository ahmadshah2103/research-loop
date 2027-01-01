"""LLM key-pool router and provider adapters."""

from research_loop.router.adapters import GeminiAdapter, OpenAICompatibleAdapter
from research_loop.router.errors import (
    AllKeysDisabledError,
    AuthError,
    NoKeysConfiguredError,
    ProviderError,
    RateLimitError,
    RouterError,
    RouterStoppedError,
    TransientError,
    WaitTimeoutError,
)
from research_loop.router.router import KeyPoolRouter
from research_loop.router.types import LLMRequest, LLMResponse, Message, ProviderAdapter

__all__ = [
    "AllKeysDisabledError",
    "AuthError",
    "GeminiAdapter",
    "KeyPoolRouter",
    "LLMRequest",
    "LLMResponse",
    "Message",
    "NoKeysConfiguredError",
    "OpenAICompatibleAdapter",
    "ProviderAdapter",
    "ProviderError",
    "RateLimitError",
    "RouterError",
    "RouterStoppedError",
    "TransientError",
    "WaitTimeoutError",
]
