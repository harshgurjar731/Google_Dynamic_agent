"""Pure ASGI middleware: one trace per mutating user action against the API.

Reads are not traced (UI polling would bury the real actions). Sign-in, account and
admin requests carry passwords, invites and keys: they run inside ``tracing.private()``
and are recorded only in the local audit log. Vault bodies are never captured. Streamed
responses are covered fully because the span ends after the last body chunk.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlencode

from app.config import settings
from app.observability import tracing

_UNTRACED_METHODS = ("GET", "HEAD", "OPTIONS")
_UNTRACED_PREFIXES = ("/health", "/uploads", "/api/observability")
_BODY_LIMIT = 64000


def _api(path: str) -> str:
    return (getattr(settings, "API_PREFIX", "/api") or "/api").rstrip("/") + path


PRIVATE_PREFIXES = (_api("/auth/"), _api("/admin/"))
_NO_BODY_PREFIXES = (_api("/vault"),)


def is_private_path(path: str) -> bool:
    return any(path.startswith(p) for p in PRIVATE_PREFIXES)


def _scrub_query(query: str) -> str:
    if not query:
        return ""
    pairs = [(k, tracing.REDACTED if tracing.is_secret_field(k) else v) for k, v in parse_qsl(query, keep_blank_values=True)]
    return urlencode(pairs)


def _header(scope: Dict[str, Any], name: bytes) -> str:
    for k, v in scope.get("headers") or []:
        if k.lower() == name:
            return v.decode("latin-1")
    return ""


class ActionTracingMiddleware:
    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path") or "/"
        if is_private_path(path):
            with tracing.private():
                return await self.app(scope, receive, send)
        method = (scope.get("method") or "GET").upper()
        if method in _UNTRACED_METHODS or path.startswith(_UNTRACED_PREFIXES) or not tracing.enabled():
            return await self.app(scope, receive, send)

        capture = not path.startswith(_NO_BODY_PREFIXES)
        is_json = "json" in _header(scope, b"content-type").lower()
        body: List[bytes] = []
        size = {"n": 0}
        status = {"code": 0}

        async def _receive():
            message = await receive()
            if message.get("type") == "http.request":
                chunk = message.get("body") or b""
                size["n"] += len(chunk)
                if capture and sum(len(b) for b in body) < _BODY_LIMIT:
                    body.append(chunk)
            return message

        async def _send(message):
            if message.get("type") == "http.response.start":
                status["code"] = int(message.get("status") or 0)
            await send(message)

        query = (scope.get("query_string") or b"").decode("latin-1")
        attrs = {"http.request.method": method, "url.path": path, "url.query": _scrub_query(query) or None,
                 "user_agent.original": _header(scope, b"user-agent")[:300] or None,
                 "app.action": f"{method} {path}"}
        started = time.monotonic()
        with tracing.span(f"{method} {path}", "http", attrs={k: v for k, v in attrs.items() if v is not None},
                          root=True) as span:
            try:
                await self.app(scope, _receive, _send)
            finally:
                route = scope.get("route")
                template = getattr(route, "path", None) or path
                try:
                    if span.is_recording():
                        span.update_name(f"{method} {template}")
                except Exception:  # noqa: BLE001
                    pass
                out: Dict[str, Any] = {"http.route": template, "app.endpoint": getattr(route, "name", None),
                                       "http.response.status_code": status["code"] or None,
                                       "http.request.body.size": size["n"],
                                       "app.duration_ms": int((time.monotonic() - started) * 1000)}
                for k, v in (scope.get("path_params") or {}).items():
                    out[f"app.param.{k}"] = str(v)
                if capture and body:
                    raw = b"".join(body)[:_BODY_LIMIT]
                    try:
                        parsed = json.loads(raw.decode("utf-8")) if is_json or raw[:1] in (b"{", b"[") else None
                    except (ValueError, UnicodeDecodeError):
                        parsed = None
                    out["app.request.body"] = (json.dumps(tracing.scrub(parsed), ensure_ascii=False)
                                               if parsed is not None else f"[{len(raw)} bytes, not JSON — not exported]")
                tracing.set_attrs(span, {k: v for k, v in out.items() if v is not None})
                if status["code"] >= 500:
                    tracing.mark_error(span, f"HTTP {status['code']}", error_type="http_error")
                elif status["code"] >= 400:
                    tracing.set_attrs(span, {"app.outcome": "rejected"})
