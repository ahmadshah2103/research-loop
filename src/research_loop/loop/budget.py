"""Per-cycle and per-run token budget controls."""

from __future__ import annotations


class TokenBudgetExceeded(RuntimeError):
    """Raised when a configured cycle or run token budget is exhausted."""

    def __init__(self, message: str, *, scope: str, used: int, limit: int) -> None:
        super().__init__(message)
        self.scope = scope
        self.used = used
        self.limit = limit


def estimate_tokens(*parts: str) -> int:
    """Cheap token estimate (~4 chars/token) used when a provider omits usage."""
    chars = sum(len(part or "") for part in parts)
    return max(1, (chars + 3) // 4) if chars else 0


def check_token_budget(
    *,
    cycle_used: int,
    run_used: int,
    max_tokens_per_cycle: int | None,
    max_tokens_per_run: int | None,
    upcoming: int = 0,
) -> None:
    """Raise TokenBudgetExceeded when the next call would breach a budget."""
    cycle_limit = int(max_tokens_per_cycle or 0)
    run_limit = int(max_tokens_per_run or 0)
    projected_cycle = max(0, int(cycle_used)) + max(0, int(upcoming))
    projected_run = max(0, int(run_used)) + max(0, int(upcoming))
    if cycle_limit > 0 and projected_cycle > cycle_limit:
        raise TokenBudgetExceeded(
            f"per-cycle token budget exhausted ({projected_cycle} > {cycle_limit})",
            scope="cycle",
            used=projected_cycle,
            limit=cycle_limit,
        )
    if run_limit > 0 and projected_run > run_limit:
        raise TokenBudgetExceeded(
            f"per-run token budget exhausted ({projected_run} > {run_limit})",
            scope="run",
            used=projected_run,
            limit=run_limit,
        )
