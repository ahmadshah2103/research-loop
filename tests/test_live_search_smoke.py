"""Opt-in live search smoke tests. Excluded from default pytest/CI.

Run with:
    pytest -m live -s
"""

from __future__ import annotations

import pytest

from research_loop.search.smoke import SMOKE_QUERIES, run_live_search_smoke

pytestmark = pytest.mark.live


def test_live_filtered_ann_search_smoke() -> None:
    report = run_live_search_smoke(queries=SMOKE_QUERIES, limit=5, fetch=True)
    print(report.render())
    assert report.ok, report.render()
    assert report.arxiv_hits > 0
    assert report.openalex_hits > 0
    assert report.router_hits > 0
    assert report.fetch_ok
    # DuckDuckGo may rate-limit cloud IPs with HTTP 202/403; that must not crash
    # the smoke run, and arXiv + OpenAlex still have to return papers.
    assert report.crashes == 0
