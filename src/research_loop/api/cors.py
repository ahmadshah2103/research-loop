"""CORS allow-list for the localhost control API and the Tauri desktop shell."""

from __future__ import annotations

import re

_LOOPBACK_ORIGIN = re.compile(r"^http://(localhost|127\.0\.0\.1)(:\d+)?$")
_TAURI_ORIGINS = {"tauri://localhost", "https://tauri.localhost"}


def cors_origin_allowed(origin: str | None) -> bool:
    if not origin:
        return False
    value = origin.strip()
    if value in _TAURI_ORIGINS:
        return True
    return bool(_LOOPBACK_ORIGIN.fullmatch(value))


def cors_headers(origin: str | None) -> dict[str, str]:
    headers = {
        "Access-Control-Allow-Methods": "GET, PUT, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, Authorization",
        "Access-Control-Max-Age": "600",
        "Vary": "Origin",
    }
    if cors_origin_allowed(origin):
        headers["Access-Control-Allow-Origin"] = str(origin)
    return headers
