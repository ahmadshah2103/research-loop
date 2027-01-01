"""CORS allow-list for the localhost control API and the Tauri desktop shell."""

from __future__ import annotations

import re

_LOOPBACK_ORIGIN = re.compile(r"^http://(localhost|127\.0\.0\.1)(:\d+)?$")
_TAURI_ORIGINS = {"tauri://localhost", "https://tauri.localhost"}
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def cors_origin_allowed(origin: str | None) -> bool:
    if not origin:
        return False
    value = origin.strip()
    if value in _TAURI_ORIGINS:
        return True
    return bool(_LOOPBACK_ORIGIN.fullmatch(value))


def request_host_allowed(host_header: str | None) -> bool:
    """Return True when Host is an explicit loopback name, with optional port."""
    if not host_header:
        return False
    value = host_header.strip().lower()
    if not value:
        return False
    if value.startswith("["):
        end = value.find("]")
        hostname = value[1:end] if end != -1 else value
    elif value.count(":") == 1:
        hostname = value.rsplit(":", 1)[0]
    else:
        hostname = value
    return hostname in _LOOPBACK_HOSTS


def mutating_request_allowed(*, host: str | None, origin: str | None) -> bool:
    """Reject CSRF / DNS-rebinding mutations that are not loopback or Tauri."""
    if not request_host_allowed(host):
        return False
    if origin and origin.strip() and not cors_origin_allowed(origin):
        return False
    return True


def cors_headers(origin: str | None) -> dict[str, str]:
    headers = {
        "Access-Control-Allow-Methods": "GET, PUT, POST, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, Authorization",
        "Access-Control-Max-Age": "600",
        "Vary": "Origin",
    }
    if cors_origin_allowed(origin):
        headers["Access-Control-Allow-Origin"] = str(origin)
    return headers
