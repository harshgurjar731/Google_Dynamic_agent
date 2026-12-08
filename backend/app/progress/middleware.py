"""Pure ASGI middleware binding a request that carries ``X-Op-Id`` to its progress op
for the whole response (streamed ones included), then ending the op with its outcome.
Pure ASGI, not ``BaseHTTPMiddleware``, so streamed responses pass through untouched.
A second request reusing the same op id is not bound.
"""
from __future__ import annotations

import time
from typing import Any, Dict

from app.progress.tracker import bind, registry, unbind

_HEADER = b"x-op-id"
_SKIP_PREFIXES = ("/api/ops/", "/health", "/uploads")


class OpProgressMiddleware:
    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path") or "/"
        if path.startswith(_SKIP_PREFIXES):
            return await self.app(scope, receive, send)
        op_id = None
        for k, v in scope.get("headers") or []:
            if k.lower() == _HEADER:
                op_id = v.decode("latin-1").strip()
                break
        op = registry.begin(op_id, f"{scope.get('method', 'GET')} {path}") if op_id else None
        if op is None:
            return await self.app(scope, receive, send)

        status: Dict[str, int] = {"code": 0}

        async def _send(message):
            if message.get("type") == "http.response.start":
                status["code"] = int(message.get("status") or 0)
            await send(message)

        started = time.monotonic()
        token = bind(op)
        error = None
        try:
            await self.app(scope, receive, _send)
        except BaseException as exc:
            error = str(exc) or type(exc).__name__
            raise
        finally:
            unbind(token)
            failed = error is not None or status["code"] >= 400
            data = {"status": "failed" if failed else "completed", "http_status": status["code"] or None,
                    "ms": int((time.monotonic() - started) * 1000)}
            if error:
                data["error"] = error[:500]
            op.end(data)
