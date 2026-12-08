"""Sign-in, sign-out, session information and the signed-in person's own account. These
routes read the session cookies themselves (policy SELF), because several work without a
session. The handlers are synchronous ``def`` functions (the store is synchronous), so
Starlette runs them in its thread pool.

One person per browser: signing in as one person signs the other person out of this
browser, so an open admin session never grants rights to the next person. The policy
endpoint is not secret — the server enforces the rules regardless."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app.auth import config as acfg
from app.auth import middleware, store
from app.auth.context import Principal
from app.auth.permissions import BY_KEY, export_rules
from app.auth.store import AuthError
from app.config import settings

router = APIRouter(prefix="/auth", tags=["auth"])


# --------------------------------------------------------------------------- cookies
def _cookie_name(kind: str) -> str:
    return acfg.ADMIN_COOKIE if kind == "admin" else acfg.USER_COOKIE


def _secure(request: Request) -> bool:
    mode = acfg.cookie_secure_mode()
    if mode in ("true", "1", "yes", "on", "always"):
        return True
    if mode in ("false", "0", "no", "off", "never"):
        return False
    return middleware.is_https(request.scope)


def set_session_cookie(request: Request, response: Response, kind: str, token: str) -> None:
    kwargs: Dict[str, Any] = {"httponly": True, "samesite": "lax", "path": "/", "secure": _secure(request)}
    if kind != "admin":
        kwargs["max_age"] = acfg.user_max_hours() * 3600
    response.set_cookie(_cookie_name(kind), token, **kwargs)


def clear_session_cookie(request: Request, response: Response, kind: str) -> None:
    response.delete_cookie(_cookie_name(kind), path="/", httponly=True, samesite="lax", secure=_secure(request))


def _principal(request: Request, kind: str) -> Optional[Principal]:
    token = request.cookies.get(_cookie_name(kind))
    return store.resolve_session(kind, token) if token else None


def require_user(request: Request) -> Principal:
    p = _principal(request, "user")
    if p is None:
        raise AuthError("Sign in to continue.", 401, "unauthenticated")
    return p


def end_other_person(request: Request, response: Response, kind: str, token: str) -> None:
    """After signing in as ``kind``, revoke the browser's other session unless it is the same person."""
    other = "user" if kind == "admin" else "admin"
    other_token = request.cookies.get(_cookie_name(other))
    if not other_token:
        return
    me = store.resolve_session(kind, token)
    them = store.resolve_session(other, other_token)
    if them is not None and middleware.same_person(me, them):
        return
    try:
        store.logout(other, other_token)
    except Exception:  # noqa: BLE001 - the cookie is cleared either way
        pass
    clear_session_cookie(request, response, other)


# --------------------------------------------------------------------------- payloads
def _account_flags(p: Principal) -> Dict[str, Any]:
    from app.auth.models import Admin, User

    model = Admin if p.kind == "admin" else User
    with store._db() as db:
        acct = db.get(model, p.id)
        if acct is None:
            return {}
        return {"last_login_at": store._iso(getattr(acct, "last_login_at", None)),
                "password_changed_at": store._iso(getattr(acct, "password_changed_at", None)),
                "created_at": store._iso(getattr(acct, "created_at", None))}


def principal_payload(p: Optional[Principal]) -> Optional[Dict[str, Any]]:
    if p is None:
        return None
    out: Dict[str, Any] = {"id": p.id, "kind": p.kind, "email": p.email, "name": p.name,
                           "must_change_password": p.must_change_password, **_account_flags(p)}
    if p.kind == "user":
        out["workspace"] = {"id": p.workspace_id, "name": p.workspace_name, "role_id": p.role_id,
                            "role_name": p.role_name}
        out["permissions"] = sorted(p.permissions)
        out["workspaces"] = store.my_workspaces(p)
    return out


# --------------------------------------------------------------------------- bodies
class LoginBody(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class WorkspaceBody(BaseModel):
    workspace_id: str


class PasswordBody(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class ProfileBody(BaseModel):
    name: str = Field(max_length=120)


class LinkAcceptBody(BaseModel):
    password: str = Field(max_length=256)
    name: Optional[str] = Field(default=None, max_length=120)


# --------------------------------------------------------------------------- routes
@router.get("/session")
def session(request: Request) -> Dict[str, Any]:
    user = _principal(request, "user")
    admin = middleware.admin_for(user, _principal(request, "admin"))
    return {"user": principal_payload(user), "admin": principal_payload(admin)}


@router.get("/policy")
def policy() -> Dict[str, Any]:
    perms = [{"key": p.key, "group": p.group, "label": p.label, "description": p.description, "shared": p.shared}
             for p in BY_KEY.values()]
    return {"api_prefix": (settings.API_PREFIX or "/api"), "rules": export_rules(), "permissions": perms}


@router.get("/check")
def check(request: Request) -> Response:
    ok = _principal(request, "user") is not None or _principal(request, "admin") is not None
    return Response(status_code=204 if ok else 401)


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response) -> Dict[str, Any]:
    res = store.login("user", body.email, body.password, middleware.client_ip(request.scope),
                      request.headers.get("user-agent"))
    set_session_cookie(request, response, "user", res["token"])
    end_other_person(request, response, "user", res["token"])
    return {"ok": True, "must_change_password": bool(res.get("must_change_password"))}


@router.post("/logout")
def logout(request: Request, response: Response) -> Dict[str, Any]:
    token = request.cookies.get(acfg.USER_COOKIE)
    if token:
        store.logout("user", token)
    clear_session_cookie(request, response, "user")
    return {"ok": True}


@router.post("/logout-all")
def logout_all(request: Request, response: Response) -> Dict[str, Any]:
    p = require_user(request)
    res = store.logout_everywhere(p)
    clear_session_cookie(request, response, "user")
    return {"ok": True, "sessions_ended": int(res.get("revoked", 0))}


@router.post("/workspace")
def switch_workspace(body: WorkspaceBody, request: Request) -> Dict[str, Any]:
    p = require_user(request)
    return principal_payload(store.switch_workspace(p, body.workspace_id)) or {}


@router.post("/password")
def change_password(body: PasswordBody, request: Request) -> Dict[str, Any]:
    p = _principal(request, "user") or _principal(request, "admin")
    if p is None:
        raise AuthError("Sign in to continue.", 401, "unauthenticated")
    return store.change_password(p, body.current_password, body.new_password)


@router.patch("/profile")
def update_profile(body: ProfileBody, request: Request) -> Dict[str, Any]:
    p = _principal(request, "user") or _principal(request, "admin")
    if p is None:
        raise AuthError("Sign in to continue.", 401, "unauthenticated")
    return store.update_profile(p, body.name)


@router.get("/sessions")
def sessions(request: Request) -> Dict[str, Any]:
    p = require_user(request)
    return {"sessions": store.list_sessions(p)}


@router.delete("/sessions/{public_id}")
def revoke_session(public_id: str, request: Request) -> Dict[str, Any]:
    p = require_user(request)
    return store.revoke_session(p, public_id)


@router.get("/links/{token}")
def link_info(token: str) -> Dict[str, Any]:
    return store.link_info(token)


@router.post("/links/{token}")
def accept_link(token: str, body: LinkAcceptBody, request: Request, response: Response) -> Dict[str, Any]:
    res = store.accept_link(token, body.password, body.name, middleware.client_ip(request.scope),
                            request.headers.get("user-agent"))
    kind = res.get("kind") or "user"
    set_session_cookie(request, response, kind, res["token"])
    end_other_person(request, response, kind, res["token"])
    return {"ok": True, "account": kind}
