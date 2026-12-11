"""``webhook`` action: allowlisted hosts, no plain http outside localhost/tailnet, no redirects."""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.rules.actions import ActionError
from app.rules.model import RuleError
from app.rules.registry import ActionContext, Registry

_KEYS = {"url", "method", "json"}
_METHODS = ("POST", "GET", "PUT")
HTTP_TIMEOUT_S = 10.0
BODY_LIMIT = 1024
_TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
_TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


def validate(params: Any) -> None:
    if not isinstance(params, Mapping):
        raise RuleError("webhook needs a mapping with at least 'url'")
    unknown = sorted(set(params) - _KEYS)
    if unknown:
        raise RuleError(f"unknown webhook key '{unknown[0]}'")
    if not isinstance(params.get("url"), str) or not params["url"]:
        raise RuleError("webhook needs a non-empty string 'url'")
    method = params.get("method", "POST")
    if not isinstance(method, str) or method.upper() not in _METHODS:
        raise RuleError(f"webhook 'method' must be one of {', '.join(_METHODS)}")


def _is_private_http_host(host: str) -> bool:
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".ts.net"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip in _TAILNET_V4 or ip in _TAILNET_V6


def check_url(url: str, allowed_hosts: tuple[str, ...]) -> None:
    """Raise ActionError unless ``url`` may be called. Host first, then scheme."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        raise ActionError("invalid url") from None
    if parts.scheme not in ("http", "https") or not host:
        raise ActionError("invalid url")
    if host not in allowed_hosts:
        raise ActionError(f"host not allowed: {host}")
    if parts.scheme == "http" and not _is_private_http_host(host):
        raise ActionError("plain http only to localhost or the tailnet")


async def execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    url = params["url"]
    check_url(url, ctx.settings.webhook_hosts)
    method = str(params.get("method", "POST")).upper()
    if method not in _METHODS:
        raise ActionError(f"invalid method {method!r}")
    kwargs: dict[str, Any] = {"json": params["json"]} if "json" in params else {}
    try:
        async with ctx.http.stream(
            method, url, follow_redirects=False, timeout=HTTP_TIMEOUT_S, **kwargs
        ) as resp:
            if resp.is_redirect or 300 <= resp.status_code < 400:
                raise ActionError("redirect not followed")
            if not resp.is_success:
                raise ActionError(f"HTTP {resp.status_code}")
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                buf += chunk
                if len(buf) >= BODY_LIMIT:
                    break
            status = resp.status_code
    except httpx.HTTPError as exc:
        raise ActionError(f"request failed: {type(exc).__name__}") from None
    body = bytes(buf[:BODY_LIMIT]).decode("utf-8", errors="replace")
    return {"status": status, "body": body}


def register(registry: Registry) -> None:
    registry.register_action("webhook", validate, execute, timeout_s=15.0)
