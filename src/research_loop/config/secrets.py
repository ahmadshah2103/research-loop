"""API-key masking helpers. Raw secrets must never appear in logs or errors."""

from __future__ import annotations

import re
from collections.abc import Iterable

_BEARER_RE = re.compile(r"(?i)(bearer\s+)(\S+)")
_KEY_QUERY_RE = re.compile(r"(?i)([?&](?:key|api_key|api-key)=)([^&\s]+)")


def mask_secret(value: str | None) -> str:
    """Return a short masked form of a secret, never the raw value."""
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}...{value[-4:]}"


def redact_secrets(text: str, secrets: Iterable[str] | None = None) -> str:
    """Replace known secrets and common credential patterns in *text*."""
    if not text:
        return text
    redacted = text
    if secrets:
        # Longest first so overlapping prefixes cannot leak a remainder.
        for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
            if secret in redacted:
                redacted = redacted.replace(secret, mask_secret(secret))
    redacted = _BEARER_RE.sub(lambda m: m.group(1) + mask_secret(m.group(2)), redacted)
    redacted = _KEY_QUERY_RE.sub(lambda m: m.group(1) + mask_secret(m.group(2)), redacted)
    return redacted
