"""Typed configuration models for providers, routing, and state caps."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from research_loop.config.secrets import mask_secret

ProviderType = Literal["gemini", "openai_compatible"]
RpdReset = Literal["utc_midnight", "pacific_midnight", "rolling_24h"]

LIVING_FILES = ("beliefs", "tensions", "analogies", "dead_ends", "discoveries")

# Compact living-state defaults: ~15–20 items and ~4–8 KB per file (~26 KB total).
DEFAULT_CAPS: dict[str, dict[str, int]] = {
    "beliefs": {"max_items": 20, "max_bytes": 6_144},
    "tensions": {"max_items": 16, "max_bytes": 5_120},
    "analogies": {"max_items": 16, "max_bytes": 4_096},
    "dead_ends": {"max_items": 16, "max_bytes": 5_120},
    "discoveries": {"max_items": 20, "max_bytes": 6_144},
}


@dataclass
class FileCap:
    max_items: int
    max_bytes: int

    def __post_init__(self) -> None:
        if self.max_items < 1:
            raise ValueError("max_items must be >= 1")
        if self.max_bytes < 1:
            raise ValueError("max_bytes must be >= 1")


@dataclass
class ProviderConfig:
    name: str
    type: ProviderType
    api_keys: list[str] = field(default_factory=list)
    model: str = ""
    priority: int = 0
    base_url: str | None = None
    extra_headers: dict[str, str] = field(default_factory=dict)
    rpm: int | None = None
    rpd: int | None = None
    rpd_reset: RpdReset = "utc_midnight"
    timeout_seconds: float = 60.0

    def __repr__(self) -> str:
        masked = [mask_secret(k) for k in self.api_keys]
        return (
            f"ProviderConfig(name={self.name!r}, type={self.type!r}, "
            f"api_keys={masked!r}, model={self.model!r}, priority={self.priority!r}, "
            f"base_url={self.base_url!r}, rpm={self.rpm!r}, rpd={self.rpd!r}, "
            f"rpd_reset={self.rpd_reset!r})"
        )


@dataclass
class RouterConfig:
    default_cooldown_seconds: float = 60.0
    transient_cooldown_seconds: float = 5.0
    max_wait_seconds: float | None = None


@dataclass
class StateConfig:
    workspace_dir: str = "./workspace"
    caps: dict[str, FileCap] = field(default_factory=dict)

    def cap_for(self, name: str) -> FileCap:
        if name in self.caps:
            return self.caps[name]
        defaults = DEFAULT_CAPS[name]
        return FileCap(max_items=defaults["max_items"], max_bytes=defaults["max_bytes"])


@dataclass
class AppConfig:
    providers: list[ProviderConfig] = field(default_factory=list)
    router: RouterConfig = field(default_factory=RouterConfig)
    state: StateConfig = field(default_factory=StateConfig)

    def __repr__(self) -> str:
        return (
            f"AppConfig(providers={self.providers!r}, router={self.router!r}, "
            f"state={self.state!r})"
        )

    def all_secrets(self) -> list[str]:
        secrets: list[str] = []
        for provider in self.providers:
            secrets.extend(k for k in provider.api_keys if k)
        return secrets

    def sorted_providers(self) -> list[ProviderConfig]:
        return sorted(self.providers, key=lambda p: (p.priority, p.name))


def default_state_caps() -> dict[str, FileCap]:
    return {
        name: FileCap(max_items=vals["max_items"], max_bytes=vals["max_bytes"])
        for name, vals in DEFAULT_CAPS.items()
    }


def parse_caps(raw: dict[str, Any] | None) -> dict[str, FileCap]:
    caps = default_state_caps()
    if not raw:
        return caps
    for name, values in raw.items():
        if name not in LIVING_FILES:
            raise ValueError(f"Unknown living file cap: {name}")
        if not isinstance(values, dict):
            raise ValueError(f"Cap for {name} must be a mapping")
        current = caps[name]
        caps[name] = FileCap(
            max_items=int(values.get("max_items", current.max_items)),
            max_bytes=int(values.get("max_bytes", current.max_bytes)),
        )
    return caps
