"""Shared LLM request/response types and the provider adapter protocol."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class Message:
    role: str
    content: str


@dataclass
class LLMRequest:
    prompt: str | None = None
    messages: list[Message] | None = None
    system: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    json_mode: bool = False
    model: str | None = None

    def resolved_messages(self) -> list[Message]:
        if self.messages:
            return list(self.messages)
        if self.prompt is not None:
            return [Message(role="user", content=self.prompt)]
        raise ValueError("LLMRequest requires prompt or messages")


@dataclass
class LLMResponse:
    text: str
    model: str
    provider: str
    key_id: str
    usage: dict[str, Any] | None = None
    raw: dict[str, Any] | None = field(default=None, repr=False)


class ProviderAdapter(Protocol):
    name: str

    def complete(self, request: LLMRequest, api_key: str) -> LLMResponse:
        """Execute a completion with the given API key."""
        ...
