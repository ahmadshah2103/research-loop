"""Security helpers: project slugs, SSRF guards, loopback bind checks, redaction."""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import unquote, urlparse

from research_loop.config.secrets import redact_secrets

PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_BLOCKED_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
    "metadata.google.com",
    "metadata.goog",
}
_BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".lan",
    ".home",
    ".corp",
)
_METADATA_IPS = {
    "169.254.169.254",
    "169.254.170.2",
    "fd00:ec2::254",
}
# Explicit SSRF denylist. Do not use ip.is_private: on modern Python that flag
# also covers 198.18.0.0/15, which some DNS proxies use for public names.
_BLOCKED_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("255.255.255.255/32"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
)


class SecurityError(ValueError):
    """Raised when a request or URL fails a security check."""


def validate_project_id(project_id: str | None) -> str:
    """Return a safe project slug or raise SecurityError.

    Rejects path separators, ``..``, encoded traversal, and empty values.
    """
    raw = unquote(str(project_id or "")).strip()
    if not raw or raw in {".", ".."}:
        raise SecurityError("project_id is required")
    if any(part in raw for part in ("/", "\\", "..", "\x00")):
        raise SecurityError("project_id must be a simple slug")
    if not PROJECT_ID_RE.fullmatch(raw):
        raise SecurityError(
            "project_id must match [a-z0-9][a-z0-9-]{0,62} with no path characters"
        )
    return raw


def slugify_project_id(name: str) -> str:
    """Build a filesystem-safe slug from a human project name."""
    text = (name or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    if not text:
        text = "project"
    if text[0].isdigit():
        text = f"p-{text}"
    return validate_project_id(text[:63].rstrip("-") or "project")


def safe_join(root: Path, *parts: str) -> Path:
    """Join *parts* under *root* and reject any escape from that directory."""
    base = root.resolve()
    candidate = base.joinpath(*parts).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise SecurityError("path escapes the allowed directory") from exc
    return candidate


def is_loopback_host(host: str | None) -> bool:
    value = (host or "").strip().lower()
    if value in {"127.0.0.1", "localhost", "::1"}:
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def assert_bind_host(host: str, *, allow_non_loopback: bool = False) -> str:
    """Refuse non-loopback binds unless the operator explicitly overrides."""
    value = (host or "").strip() or "127.0.0.1"
    if allow_non_loopback:
        return value
    if not is_loopback_host(value):
        raise SecurityError(
            f"Refusing to bind API to non-loopback host {value!r}; "
            "pass --allow-non-loopback to override"
        )
    return value


def is_blocked_ip(address: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for loopback, private, link-local, metadata, multicast, or reserved IPs."""
    try:
        ip = (
            address
            if isinstance(address, (ipaddress.IPv4Address, ipaddress.IPv6Address))
            else ipaddress.ip_address(str(address))
        )
    except ValueError:
        return False
    if str(ip) in _METADATA_IPS:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return is_blocked_ip(ip.ipv4_mapped)
    return any(ip in network for network in _BLOCKED_NETWORKS)


def hostname_is_blocked(hostname: str | None) -> bool:
    host = (hostname or "").strip().lower().rstrip(".")
    if not host:
        return True
    if host in _BLOCKED_HOSTS:
        return True
    if any(host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES):
        return True
    try:
        return is_blocked_ip(host)
    except Exception:
        return False


def resolve_host_ips(hostname: str) -> list[str]:
    """Resolve *hostname* to IP strings. Empty list means resolution failed."""
    try:
        infos = socket.getaddrinfo(hostname, None)
    except (socket.gaierror, OSError, ValueError):
        return []
    found: list[str] = []
    seen: set[str] = set()
    for info in infos:
        ip = str(info[4][0])
        if ip not in seen:
            seen.add(ip)
            found.append(ip)
    return found


def url_is_safe_to_fetch(url: str | None, *, resolve_dns: bool = True) -> bool:
    """Return True only for public http(s) URLs that are safe to fetch."""
    if not url or not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    host = parsed.hostname
    if hostname_is_blocked(host):
        return False
    if host is None:
        return False
    try:
        ipaddress.ip_address(host)
        return not is_blocked_ip(host)
    except ValueError:
        pass
    if not resolve_dns:
        return True
    for ip in resolve_host_ips(host):
        if is_blocked_ip(ip):
            return False
    return True


def require_safe_fetch_url(url: str | None, *, resolve_dns: bool = True) -> str:
    target = (url or "").strip()
    if not url_is_safe_to_fetch(target, resolve_dns=resolve_dns):
        raise SecurityError(f"Refusing to fetch unsafe URL {target!r}")
    return target


def redact_text(text: str, secrets: Iterable[str] | None = None) -> str:
    return redact_secrets(text or "", secrets)


class RedactingFilter(logging.Filter):
    """Strip known secrets from log records."""

    def __init__(self, secrets: Iterable[str] | None = None) -> None:
        super().__init__()
        self.secrets = [item for item in (secrets or []) if item]

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        record.msg = redact_text(message, self.secrets)
        record.args = ()
        return True
