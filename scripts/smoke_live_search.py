#!/usr/bin/env python3
"""Opt-in live search smoke test against arXiv, OpenAlex, and DuckDuckGo.

This script makes real network calls. It is not part of default pytest/CI.

    python scripts/smoke_live_search.py
"""

from __future__ import annotations

import sys

from research_loop.search.smoke import run_live_search_smoke


def main() -> int:
    report = run_live_search_smoke()
    print(report.render())
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
