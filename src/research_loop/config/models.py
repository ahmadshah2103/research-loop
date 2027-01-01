"""Typed configuration models for providers, routing, and state caps."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from research_loop.config.secrets import mask_secret

ProviderType = Literal["gemini", "openai_compatible"]
RpdReset = Literal["utc_midnight", "pacific_midnight", "rolling_24h"]

LIVING_FILES = ("beliefs", "tensions", "analogies", "dead_ends", "discoveries")

# Living-state defaults: beliefs/tensions/discoveries stay compact; analogies and
# dead ends keep a 16 KB floor so cycle-1 entries survive into later cycles.
DEFAULT_CAPS: dict[str, dict[str, int]] = {
    "beliefs": {"max_items": 20, "max_bytes": 6_144},
    "tensions": {"max_items": 16, "max_bytes": 5_120},
    "analogies": {"max_items": 16, "max_bytes": 16_384},
    "dead_ends": {"max_items": 16, "max_bytes": 16_384},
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
    max_transient_retries: int = 3
    transient_backoff_base_seconds: float = 5.0
    transient_backoff_cap_seconds: float = 60.0
    transient_failover_cooldown_seconds: float = 60.0

    def __post_init__(self) -> None:
        if self.max_transient_retries < 1:
            raise ValueError("max_transient_retries must be >= 1")
        if self.transient_backoff_base_seconds < 0:
            raise ValueError("transient_backoff_base_seconds must be >= 0")
        if self.transient_backoff_cap_seconds < 0:
            raise ValueError("transient_backoff_cap_seconds must be >= 0")
        if self.transient_failover_cooldown_seconds < 0:
            raise ValueError("transient_failover_cooldown_seconds must be >= 0")


DEFAULT_SEARCH_ADAPTERS = ("context_dev", "arxiv", "open_web")
SearchMode = Literal["merge", "fallback"]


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
class SearchConfig:
    adapters: list[str] = field(default_factory=lambda: list(DEFAULT_SEARCH_ADAPTERS))
    max_queries_per_cycle: int = 3
    max_results_per_query: int = 8
    fetch_top_pages: int = 2
    max_fetched_page_chars: int = 10_000
    timeout_seconds: float = 20.0
    max_fetch_bytes: int = 500_000
    arxiv_min_interval_seconds: float = 3.0
    context_dev_api_key: str = ""
    context_dev_base_url: str = "https://api.context.dev/v1"
    user_agent: str = "research-loop/0.7 (https://github.com/ahmadshah2103/research-loop)"
    max_retry_wait_seconds: float = 5.0
    mode: SearchMode | str = "merge"

    def __post_init__(self) -> None:
        if self.max_queries_per_cycle < 1:
            raise ValueError("max_queries_per_cycle must be >= 1")
        if self.max_results_per_query < 1:
            raise ValueError("max_results_per_query must be >= 1")
        if self.fetch_top_pages < 0:
            raise ValueError("fetch_top_pages must be >= 0")
        if self.max_fetched_page_chars < 1:
            raise ValueError("max_fetched_page_chars must be >= 1")
        if self.max_fetch_bytes < 1:
            raise ValueError("max_fetch_bytes must be >= 1")
        mode = str(self.mode or "merge").strip().lower()
        if mode not in {"merge", "fallback"}:
            raise ValueError("search.mode must be 'merge' or 'fallback'")
        self.mode = mode

    def resolved_mode(self, adapter_count: int | None = None) -> str:
        """Return merge when multiple adapters are configured unless fallback is explicit."""
        count = len(self.adapters) if adapter_count is None else adapter_count
        if self.mode == "fallback":
            return "fallback"
        if count <= 1:
            return "fallback"
        return "merge"

    def __repr__(self) -> str:
        return (
            f"SearchConfig(adapters={self.adapters!r}, mode={self.mode!r}, "
            f"max_queries_per_cycle={self.max_queries_per_cycle!r}, "
            f"max_results_per_query={self.max_results_per_query!r}, "
            f"context_dev_api_key={mask_secret(self.context_dev_api_key)!r})"
        )


DEFAULT_STAGE_TEMPERATURES = {
    "target": 0.3,
    "explore": 0.7,
    "falsify": 0.1,
    "prior_art": 0.1,
    "compress": 0.1,
    "repair": 0.0,
}


@dataclass
class LoopConfig:
    dry_cycle_threshold: int = 3
    max_json_retries: int = 2
    explore_queries: int = 2
    falsify_queries: int = 1
    persist_router_state: bool = True
    daemon_idle_seconds: float = 1.0
    prior_art_enabled: bool = True
    prior_art_queries: int = 2
    max_consecutive_same_frontier: int = 2
    max_fetched_page_chars: int = 10_000
    max_tokens_per_cycle: int = 100_000
    max_tokens_per_run: int = 0
    temperatures: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_STAGE_TEMPERATURES)
    )

    def __post_init__(self) -> None:
        if self.dry_cycle_threshold < 1:
            raise ValueError("dry_cycle_threshold must be >= 1")
        if self.max_json_retries < 0:
            raise ValueError("max_json_retries must be >= 0")
        if self.explore_queries < 0:
            raise ValueError("explore_queries must be >= 0")
        if self.falsify_queries < 0:
            raise ValueError("falsify_queries must be >= 0")
        if self.prior_art_queries < 0:
            raise ValueError("prior_art_queries must be >= 0")
        if self.max_consecutive_same_frontier < 1:
            raise ValueError("max_consecutive_same_frontier must be >= 1")
        if self.max_fetched_page_chars < 1:
            raise ValueError("max_fetched_page_chars must be >= 1")
        if self.max_tokens_per_cycle < 0:
            raise ValueError("max_tokens_per_cycle must be >= 0")
        if self.max_tokens_per_run < 0:
            raise ValueError("max_tokens_per_run must be >= 0")
        merged = dict(DEFAULT_STAGE_TEMPERATURES)
        for key, value in (self.temperatures or {}).items():
            merged[str(key)] = float(value)
        self.temperatures = merged

    def temperature_for(self, stage: str) -> float:
        if stage not in self.temperatures:
            raise ValueError(f"Unknown loop stage temperature {stage!r}")
        return float(self.temperatures[stage])


@dataclass
class AppConfig:
    providers: list[ProviderConfig] = field(default_factory=list)
    router: RouterConfig = field(default_factory=RouterConfig)
    state: StateConfig = field(default_factory=StateConfig)
    search: SearchConfig = field(default_factory=SearchConfig)
    loop: LoopConfig = field(default_factory=LoopConfig)

    def __repr__(self) -> str:
        return (
            f"AppConfig(providers={self.providers!r}, router={self.router!r}, "
            f"state={self.state!r}, search={self.search!r}, loop={self.loop!r})"
        )

    def all_secrets(self) -> list[str]:
        secrets: list[str] = []
        for provider in self.providers:
            secrets.extend(k for k in provider.api_keys if k)
        if self.search.context_dev_api_key:
            secrets.append(self.search.context_dev_api_key)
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
