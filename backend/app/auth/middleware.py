"""Pure ASGI authentication and authorization middleware.

CSRF origin checks, the deny-by-default route policy, session resolution and
permission checks for every ``/api`` request and for protected static paths. It is
pure ASGI, not ``BaseHTTPMiddleware``, so the context variables it sets reach the
endpoint, its streaming body and any task the endpoint starts.

An admin cookie never lends rights to someone else: a browser can hold an admin
cookie from the console and a user cookie for another person, so the admin cookie
counts only when no user is signed in or the user is the same person (``admin_for``).
"""
from __future__ import annotations

import json
import logging
from http.cookies import CookieError, SimpleCookie
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import anyio

from app.auth import config as acfg
from app.auth import permissions
from app.auth.context import Principal, use_principal

logger = logging.getLogger(__name__)

_PROTECTED_STATIC = ("/uploads/", "/docs", "/redoc", "/openapi.json")
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def _headers(scope: Dict[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k, v in scope.get("headers") or []:
        key = k.decode("latin-1").lower()
        if key not in out:
            out[key] = v.decode("latin-1")
    return out


def cookies(scope: Dict[str, Any]) -> Dict[str, str]:
    raw = _headers(scope).get("cookie", "")
    if not raw:
        return {}
    jar = SimpleCookie()
    try:
        jar.load(raw)
    except CookieError:
        return {}
    return {k: m.value for k, m in jar.items()}


def client_ip(scope: Dict[str, Any]) -> Optional[str]:
    if acfg.trust_forwarded_for():
        fwd = _headers(scope).get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()[:64] or None
    client = scope.get("client")
    return client[0] if client else None


def is_https(scope: Dict[str, Any]) -> bool:
    proto = _headers(scope).get("x-forwarded-proto", "")
    if proto:
        return proto.split(",")[0].strip().lower() == "https"
    return scope.get("scheme") == "https"


def _cors_origins() -> list:
    from app.config import settings

    raw = getattr(settings, "CORS_ORIGINS", []) or []
    if isinstance(raw, str):
        raw = [o.strip() for o in raw.split(",")]
    return [o.rstrip("/") for o in raw if o and o.strip() != "*"]


def _same_origin(scope: Dict[str, Any]) -> bool:
    h = _headers(scope)
    origin = h.get("origin") or h.get("referer") or ""
    if not origin:
        return True  # non-browser clients send neither
    parsed = urlparse(origin)
    host = (parsed.netloc or "").lower()
    hosts = {(h.get("host") or "").lower()}
    if h.get("x-forwarded-host"):
        hosts.add(h["x-forwarded-host"].split(",")[0].strip().lower())
    if host and host in hosts:
        return True
    base = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    return base in _cors_origins()


async def resolve(kind: str, token: Optional[str]) -> Optional[Principal]:
    if not token:
        return None
    from app.auth import store

    return await anyio.to_thread.run_sync(store.resolve_session, kind, token)


def _api_path(path: str) -> Optional[str]:
    from app.config import settings

    prefix = (getattr(settings, "API_PREFIX", "/api") or "/api").rstrip("/")
    if path == prefix:
        return "/"
    if path.startswith(prefix + "/"):
        return path[len(prefix):]
    return None


async def _send_json(send, status: int, body: Dict[str, Any]) -> None:
    data = json.dumps(body).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store"),
                            (b"content-length", str(len(data)).encode())]})
    await send({"type": "http.response.body", "body": data})


def same_person(a: Optional[Principal], b: Optional[Principal]) -> bool:
    if a is None or b is None:
        return False
    return (a.email or "").strip().lower() == (b.email or "").strip().lower()


def admin_for(user: Optional[Principal], admin: Optional[Principal]) -> Optional[Principal]:
    if admin is None:
        return None
    if user is None or same_person(user, admin):
        return admin
    return None


async def _resolve_admin(jar: Dict[str, str], user: Optional[Principal] = None, *,
                         user_known: bool = False) -> Optional[Principal]:
    admin = await resolve("admin", jar.get(acfg.ADMIN_COOKIE))
    if admin is None:
        return None
    if not user_known:
        user = await resolve("user", jar.get(acfg.USER_COOKIE))
    return admin_for(user, admin)


class AuthMiddleware:
    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        method = (scope.get("method") or "GET").upper()
        if method == "OPTIONS":
            return await self.app(scope, receive, send)
        path = scope.get("path") or "/"
        api_path = _api_path(path)
        protected_static = api_path is None and any(path.startswith(p) for p in _PROTECTED_STATIC)
        if api_path is None and not protected_static:
            return await self.app(scope, receive, send)

        jar = cookies(scope)
        has_session = acfg.USER_COOKIE in jar or acfg.ADMIN_COOKIE in jar
        if method not in _SAFE_METHODS and has_session and not _same_origin(scope):
            return await _send_json(send, 403, {"detail": "Cross-site request refused.", "code": "csrf"})

        if protected_static:
            user = await resolve("user", jar.get(acfg.USER_COOKIE))
            principal = user or await _resolve_admin(jar, user, user_known=True)
            if principal is None:
                return await _send_json(send, 401, {"detail": "Sign in to continue.", "code": "unauthenticated"})
            with use_principal(principal):
                return await self.app(scope, receive, send)

        rule = permissions.match(method, api_path)
        if rule is None:
            logger.warning("No access rule for %s %s; denied", method, api_path)
            return await _send_json(send, 403, {"detail": "This endpoint is not available.", "code": "no_policy"})
        if rule.access in (permissions.PUBLIC, permissions.SELF):
            return await self.app(scope, receive, send)

        principal: Optional[Principal] = None
        want_admin = False
        if rule.access == permissions.ADMIN:
            want_admin = True
            principal = await _resolve_admin(jar)
        elif rule.access == permissions.ANY:
            user = await resolve("user", jar.get(acfg.USER_COOKIE))
            principal = user or await _resolve_admin(jar, user, user_known=True)
        else:
            user = await resolve("user", jar.get(acfg.USER_COOKIE))
            principal = user
            if principal is None and rule.admin_ok:
                principal = await _resolve_admin(jar, user, user_known=True)
        if principal is None:
            who = "an admin" if want_admin else "your"
            msg = f"Sign in with {who} account to continue."
            return await _send_json(send, 401, {"detail": msg, "code": "unauthenticated", "admin": want_admin})

        if principal.must_change_password and not api_path.startswith("/admin/auth/"):
            return await _send_json(send, 403, {"detail": "Set a new password before continuing.",
                                                "code": "password_change_required"})

        if rule.access == permissions.PERM and not (principal.is_admin and rule.admin_ok):
            if not any(principal.can(p) for p in rule.perms):
                role = principal.role_name or "none"
                ws = principal.workspace_name or "this workspace"
                return await _send_json(send, 403, {
                    "detail": f"Your role ({role}) in {ws} doesn't allow this. Ask your administrator if you need it.",
                    "code": "forbidden", "needs": list(rule.perms), "workspace": principal.workspace_name,
                    "role": principal.role_name})

        with use_principal(principal):
            return await self.app(scope, receive, send)
