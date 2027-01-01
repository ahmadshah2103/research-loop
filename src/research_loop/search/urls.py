"""HTTP(S) URL validation and canonicalization for grounded citations."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from research_loop.search.errors import InvalidSearchURL, UnsafeFetchURL

_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "gclid",
    "fbclid",
    "mc_cid",
    "mc_eid",
}
_ARXIV_ID_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf|html)/|arxiv\.org/pdf/)(?P<id>[0-9]+\.[0-9]+)(?:v\d+)?",
    re.IGNORECASE,
)
_HTTP_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)


def is_http_url(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def require_http_url(url: str | None) -> str:
    if not is_http_url(url):
        raise InvalidSearchURL(f"Search results require a verified http(s) URL, got {url!r}")
    return str(url).strip()


def require_safe_http_url(url: str | None, *, resolve_dns: bool = True) -> str:
    """Require http(s) and reject private, loopback, metadata, and credentialed URLs."""
    from research_loop.security import url_is_safe_to_fetch

    try:
        target = require_http_url(url)
    except InvalidSearchURL as exc:
        raise UnsafeFetchURL(str(exc)) from exc
    if not url_is_safe_to_fetch(target, resolve_dns=resolve_dns):
        raise UnsafeFetchURL(f"Refusing to fetch unsafe URL {target!r}")
    return target


def canonicalize_url(url: str) -> str:
    """Normalize a citation URL so duplicates collapse across adapters."""
    raw = require_http_url(url)
    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    port = parsed.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    else:
        netloc = host

    arxiv_id = _arxiv_canonical_id(raw)
    if arxiv_id:
        return f"https://arxiv.org/abs/{arxiv_id}"

    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS
    ]
    query = urlencode(query_pairs, doseq=True)
    return urlunparse((scheme, netloc, path, "", query, ""))


def extract_http_urls(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _HTTP_URL_RE.findall(text or ""):
        cleaned = match.rstrip(".,;:)")
        if not is_http_url(cleaned):
            continue
        canon = canonicalize_url(cleaned)
        if canon not in seen:
            seen.add(canon)
            found.append(canon)
    return found


def _arxiv_canonical_id(url: str) -> str | None:
    match = _ARXIV_ID_RE.search(url)
    if not match:
        return None
    return match.group("id")
