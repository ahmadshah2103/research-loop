"""Resilient JSON extraction from LLM outputs."""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


class JSONParseError(ValueError):
    """Raised when an LLM payload cannot be parsed as a JSON object."""


def strip_code_fences(text: str) -> str:
    raw = (text or "").strip()
    match = _FENCE_RE.search(raw)
    if match:
        return match.group(1).strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
        return raw.strip()
    return raw


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object, stripping markdown fences and surrounding prose."""
    cleaned = strip_code_fences(text)
    candidates = [cleaned]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidates.append(cleaned[start : end + 1])
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            loaded = json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc
            continue
        if isinstance(loaded, dict):
            return loaded
        last_error = JSONParseError("JSON payload must be an object")
    raise JSONParseError(f"Unable to parse JSON object from LLM output: {last_error}")


def require_fields(data: dict[str, Any], fields: tuple[str, ...]) -> None:
    missing = [name for name in fields if name not in data or data[name] in (None, "")]
    if missing:
        raise JSONParseError(f"Missing required fields: {', '.join(missing)}")
