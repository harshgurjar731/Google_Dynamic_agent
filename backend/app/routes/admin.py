"""The platform admin console's API: admin sign-in, an overview, workspaces with their
Google credentials and workers, users and memberships, roles, admins, system health,
the audit log, and every user's activity read from each workspace's Cloud Trace.
Every route except ``POST /admin/auth/login`` needs an admin session (route policy
ADMIN, enforced by the middleware). ``AuthError``s go through the ``main.py`` handler.

Sign-ins never appear in the activity logs (they are not exported to Cloud Trace; read
them in the audit log). Trace summaries do not say who acted: every exported span
carries ``enduser.id = user:<id>``, and that is how actions are attributed."""
import asyncio
import base64
import binascii
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app import health
from app.auth import middleware, permissions, store
from app.auth import config as acfg
from app.auth.context import Principal, current_principal, use_workspace
from app.auth.store import AuthError
from app.routes import auth as auth_routes
from app.routes import observability as obs

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin", tags=["admin"])

_PROVISION_TASKS: set = set()


# --------------------------------------------------------------------------- bodies
class LoginBody(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class PasswordBody(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class KeyBody(BaseModel):
    credentials: str = Field(max_length=12000)


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    credentials: str = Field(default="", max_length=12000)
    description: str = ""


class WorkspacePatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    description: Optional[str] = None
    disabled: Optional[bool] = None


class RotateBody(BaseModel):
    credentials: str = Field(max_length=12000)
    allow_other_workspace: bool = False


class Membership(BaseModel):
    workspace_id: str
    role_id: str


class UserCreate(BaseModel):
    email: str = Field(max_length=254)
    name: str = Field(default="", max_length=120)
    memberships: List[Membership] = Field(min_length=1, max_length=100)


class UserPatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    email: Optional[str] = Field(default=None, max_length=254)


class MembershipsBody(BaseModel):
    memberships: List[Membership] = Field(default_factory=list, max_length=100)


class RoleBody(BaseModel):
    name: str = Field(max_length=80)
    description: str = ""
    permissions: List[str] = Field(default_factory=list, max_length=200)


class RolePatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)
    description: Optional[str] = None
    permissions: Optional[List[str]] = Field(default=None, max_length=200)


class AdminCreate(BaseModel):
    email: str = Field(max_length=254)
    name: str = Field(default="", max_length=120)


class AdminPatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    disabled: Optional[bool] = None


# --------------------------------------------------------------------------- helpers
def _me() -> Principal:
    p = current_principal()
    if p is None or p.kind != "admin":
        raise AuthError("Sign in as an admin to continue.", 401, "unauthenticated")
    return p


def _provision_later(ws_id: str) -> None:
    from app.auth.provision import provision_workspace

    async def _run() -> None:
        try:
            await provision_workspace(ws_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("provisioning workspace %s failed: %s", ws_id, exc)

    task = asyncio.get_running_loop().create_task(_run(), name=f"provision:{ws_id}")
    _PROVISION_TASKS.add(task)
    task.add_done_callback(_PROVISION_TASKS.discard)


def _worker_summary(ws_id: str) -> Dict[str, Any]:
    from app.auth import workers

    try:
        w = workers.worker_for(ws_id)
    except Exception as exc:  # noqa: BLE001
        return {"enabled": False, "stale": True, "state": "unknown", "published_workflows": [], "deployment": None,
                "detail": str(exc)}
    return {k: w.get(k) for k in ("enabled", "stale", "state", "published_workflows", "deployment")}


# --------------------------------------------------------------------------- admin sign-in
@router.post("/auth/login")
def login(body: LoginBody, request: Request, response: Response) -> Dict[str, Any]:
    res = store.login("admin", body.email, body.password, middleware.client_ip(request.scope),
                      request.headers.get("user-agent"))
    auth_routes.set_session_cookie(request, response, "admin", res["token"])
    auth_routes.end_other_person(request, response, "admin", res["token"])
    return {"ok": True, "must_change_password": bool(res.get("must_change_password"))}


@router.post("/auth/logout")
def logout(request: Request, response: Response) -> Dict[str, Any]:
    token = request.cookies.get(acfg.ADMIN_COOKIE)
    if token:
        store.logout("admin", token)
    auth_routes.clear_session_cookie(request, response, "admin")
    return {"ok": True}


@router.get("/auth/me")
def me() -> Dict[str, Any]:
    return auth_routes.principal_payload(_me()) or {}


@router.post("/auth/password")
def change_password(body: PasswordBody) -> Dict[str, Any]:
    return store.change_password(_me(), body.current_password, body.new_password)


@router.get("/auth/sessions")
def sessions() -> Dict[str, Any]:
    return {"sessions": store.list_sessions(_me())}


@router.delete("/auth/sessions/{public_id}")
def revoke_session(public_id: str) -> Dict[str, Any]:
    return store.revoke_session(_me(), public_id)


# --------------------------------------------------------------------------- overview
@router.get("/overview")
def overview() -> Dict[str, Any]:
    return {**store.overview(), "recent": store.audit_log(limit=12).get("items", [])}


@router.get("/permissions")
def permission_list() -> Dict[str, Any]:
    perms = [{"key": p.key, "group": p.group, "label": p.label, "description": p.description, "shared": p.shared}
             for p in permissions.PERMISSIONS]
    roles = [{"key": r.key, "name": r.name, "description": r.description, "permissions": list(r.permissions)}
             for r in permissions.SYSTEM_ROLES]
    return {"permissions": perms, "system_roles": roles}


# --------------------------------------------------------------------------- workspaces
@router.get("/workspaces")
def list_workspaces() -> Dict[str, Any]:
    rows = store.list_workspaces()
    return {"workspaces": [{**w, "worker": _worker_summary(w["id"])} for w in rows]}


@router.post("/workspaces/check-key")
def check_key(body: KeyBody) -> Dict[str, Any]:
    return store.check_key(body.credentials)


@router.post("/workspaces", status_code=201)
async def create_workspace(body: WorkspaceCreate) -> Dict[str, Any]:
    ws = await run_in_threadpool(store.create_workspace, body.name, body.credentials or None, body.description)
    _provision_later(ws["id"])
    return ws


@router.get("/workspaces/{ws_id}")
def get_workspace(ws_id: str) -> Dict[str, Any]:
    from app.auth import workers

    return {**store.get_workspace(ws_id), "worker": workers.worker_for(ws_id)}


@router.patch("/workspaces/{ws_id}")
def update_workspace(ws_id: str, body: WorkspacePatch) -> Dict[str, Any]:
    return store.update_workspace(ws_id, body.name, body.description, body.disabled)


@router.delete("/workspaces/{ws_id}")
def delete_workspace(ws_id: str) -> Dict[str, Any]:
    return store.delete_workspace(ws_id)


@router.post("/workspaces/{ws_id}/check")
async def recheck_workspace(ws_id: str) -> Dict[str, Any]:
    return await run_in_threadpool(store.recheck_key, ws_id)


@router.post("/workspaces/{ws_id}/rotate-key")
async def rotate_key(ws_id: str, body: RotateBody) -> Dict[str, Any]:
    result = await run_in_threadpool(store.rotate_key, ws_id, body.credentials, body.allow_other_workspace)
    if result.get("same_project") is not True:
        _provision_later(ws_id)
    return result


@router.get("/workspaces/{ws_id}/members")
def workspace_members(ws_id: str) -> Dict[str, Any]:
    return {"members": store.workspace_members(ws_id)}


# --------------------------------------------------------------------------- users
@router.get("/users")
def list_users(q: Optional[str] = None, workspace_id: Optional[str] = None,
               status: Optional[str] = None) -> Dict[str, Any]:
    return {"users": store.list_users(q, workspace_id, status)}


@router.post("/users", status_code=201)
def create_user(body: UserCreate) -> Dict[str, Any]:
    return store.create_user(body.email, body.name, [m.model_dump() for m in body.memberships])


@router.get("/users/{user_id}")
def get_user(user_id: str) -> Dict[str, Any]:
    activity = store.audit_log(limit=20, target_id=user_id).get("items", [])
    return {**store.get_user(user_id), "activity": activity}


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UserPatch) -> Dict[str, Any]:
    return store.update_user(user_id, body.name, body.email)


@router.put("/users/{user_id}/memberships")
def set_memberships(user_id: str, body: MembershipsBody) -> Dict[str, Any]:
    return store.set_memberships(user_id, [m.model_dump() for m in body.memberships])


@router.post("/users/{user_id}/link")
def issue_link(user_id: str) -> Dict[str, Any]:
    return store.issue_link(user_id)


@router.post("/users/{user_id}/disable")
def disable_user(user_id: str) -> Dict[str, Any]:
    return store.set_user_status(user_id, True)


@router.post("/users/{user_id}/enable")
def enable_user(user_id: str) -> Dict[str, Any]:
    return store.set_user_status(user_id, False)


@router.post("/users/{user_id}/unlock")
def unlock_user(user_id: str) -> Dict[str, Any]:
    return store.unlock_user(user_id)


@router.post("/users/{user_id}/sessions/revoke")
def revoke_user_sessions(user_id: str) -> Dict[str, Any]:
    return store.revoke_user_sessions(user_id)


@router.delete("/users/{user_id}")
def delete_user(user_id: str) -> Dict[str, Any]:
    return store.delete_user(user_id)


# --------------------------------------------------------------------------- roles
@router.get("/roles")
def list_roles() -> Dict[str, Any]:
    return {"roles": store.list_roles()}


@router.post("/roles", status_code=201)
def create_role(body: RoleBody) -> Dict[str, Any]:
    return store.create_role(body.name, body.permissions, body.description)


@router.get("/roles/{role_id}")
def get_role(role_id: str) -> Dict[str, Any]:
    return store.get_role(role_id)


@router.patch("/roles/{role_id}")
def update_role(role_id: str, body: RolePatch) -> Dict[str, Any]:
    return store.update_role(role_id, body.name, body.permissions, body.description)


@router.delete("/roles/{role_id}")
def delete_role(role_id: str, reassign_to: Optional[str] = None) -> Dict[str, Any]:
    return store.delete_role(role_id, reassign_to)


# --------------------------------------------------------------------------- admins
@router.get("/admins")
def list_admins() -> Dict[str, Any]:
    return {"admins": store.list_admins(), "me": _me().id}


@router.post("/admins", status_code=201)
def create_admin(body: AdminCreate) -> Dict[str, Any]:
    return store.create_admin(body.email, body.name)


@router.patch("/admins/{admin_id}")
def update_admin(admin_id: str, body: AdminPatch) -> Dict[str, Any]:
    return store.update_admin(admin_id, body.name, body.disabled)


@router.post("/admins/{admin_id}/link")
def admin_link(admin_id: str) -> Dict[str, Any]:
    return store.admin_link(admin_id)


@router.delete("/admins/{admin_id}")
def delete_admin(admin_id: str) -> Dict[str, Any]:
    return store.delete_admin(admin_id)


# --------------------------------------------------------------------------- health and audit
@router.get("/health")
async def admin_health(refresh: bool = False) -> Dict[str, Any]:
    return await health.admin_health(refresh)


@router.get("/audit")
def audit(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), action: Optional[str] = None,
          actor: Optional[str] = None, workspace_id: Optional[str] = None,
          target_id: Optional[str] = None) -> Dict[str, Any]:
    return store.audit_log(limit, offset, action, actor, target_id, workspace_id)


@router.get("/audit/{event_id}")
def audit_event(event_id: int) -> Dict[str, Any]:
    return store.audit_event(event_id)


# --------------------------------------------------------------------------- activity logs
def _decode_cursor(cursor: Optional[str]) -> Dict[str, Optional[str]]:
    if not cursor:
        return {}
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode() + b"=" * (-len(cursor) % 4)).decode())
        if not isinstance(data, dict):
            raise ValueError("not a dict")
        return {str(k): (str(v) if v else None) for k, v in data.items()}
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise HTTPException(status_code=422, detail="That page of results has expired. Reload the logs.")


def _encode_cursor(tokens: Dict[str, Optional[str]]) -> Optional[str]:
    live = {k: v for k, v in tokens.items() if v}
    if not live:
        return None
    return base64.urlsafe_b64encode(json.dumps(live).encode()).decode().rstrip("=")


def _people() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for u in store.list_users(include_deleted=True):
        out[f"user:{u['id']}"] = {"kind": "user", "id": u["id"], "email": u.get("email"), "name": u.get("name"),
                                  "status": u.get("status")}
    for a in store.list_admins():
        out[f"admin:{a['id']}"] = {"kind": "admin", "id": a["id"], "email": a.get("email"), "name": a.get("name"),
                                   "status": a.get("status")}
    return out


def _readable_workspaces(workspace_id: Optional[str]) -> Tuple[List[Tuple[Dict[str, Any], str]], List[Dict[str, Any]]]:
    """[(workspace, key fingerprint)] to read, one per distinct key, and error entries for the rest."""
    from app.auth import workspace_credentials as wc

    rows = store.list_workspaces()
    if workspace_id:
        rows = [w for w in rows if w["id"] == workspace_id]
        if not rows:
            raise HTTPException(status_code=404, detail="Workspace not found.")
    targets: List[Tuple[Dict[str, Any], str]] = []
    errors: List[Dict[str, Any]] = []
    seen: Dict[str, str] = {}
    for w in rows:
        key = store.workspace_key(w["id"])
        if not key:
            errors.append({"workspace_id": w["id"], "workspace_name": w.get("name"), "code": "no_key",
                           "message": "This workspace has no usable Google credentials."})
            continue
        fp = "platform" if key == "platform" else wc.fingerprint(key)
        if fp in seen:
            continue
        seen[fp] = w["id"]
        targets.append((w, fp))
    return targets, errors


@router.get("/logs")
async def activity_logs(workspace_id: Optional[str] = None, user_id: Optional[str] = None,
                        kind: Optional[str] = None, status: Optional[str] = None, q: Optional[str] = None,
                        hours: int = Query(168, ge=1, le=2160), page_size: int = Query(50, ge=1, le=100),
                        cursor: Optional[str] = None) -> Dict[str, Any]:
    from app.observability import tracing
    from app.providers import context as pctx

    if not tracing.enabled():
        return {"enabled": False, "items": [], "cursor": None, "has_more": False, "errors": []}
    tokens = _decode_cursor(cursor)
    targets, errors = await asyncio.to_thread(_readable_workspaces, workspace_id)
    if cursor:
        targets = [t for t in targets if t[0]["id"] in tokens]
    actor_ref = f"user:{user_id}" if user_id else None

    async def _read(w: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        with use_workspace(w["id"]):
            ctx = await asyncio.to_thread(pctx.context_for_workspace, w["id"])
            page = await obs.search_actions(actor_ref, kind, q, hours, page_size, tokens.get(w["id"]), ctx=ctx)
        return w["id"], page

    results = await asyncio.gather(*[_read(w) for w, _ in targets], return_exceptions=True)
    people = await asyncio.to_thread(_people)
    items: List[Dict[str, Any]] = []
    next_tokens: Dict[str, Optional[str]] = {}
    for (w, _), res in zip(targets, results):
        if isinstance(res, BaseException):
            detail = getattr(res, "detail", None) or str(res)
            errors.append({"workspace_id": w["id"], "workspace_name": w.get("name"), "code": "read_failed",
                           "message": str(detail)[:500]})
            continue
        _, page = res
        next_tokens[w["id"]] = page.get("cursor")
        for row in page.get("items") or []:
            http_status = row.get("http_status")
            try:
                http_error = int(http_status) >= 400
            except (TypeError, ValueError):
                http_error = False
            is_error = row.get("status") == "ERROR" or http_error
            if status == "error" and not is_error or status == "ok" and is_error:
                continue
            ref = row.get("actor_ref")
            actor = people.get(ref) if ref else None
            if ref and actor is None:
                actor = {"ref": ref, "status": "unknown"}
            items.append({**row, "workspace_id": row.get("workspace_id") or w["id"],
                          "workspace_name": w.get("name"), "read_from": w["id"], "actor": actor})
    items.sort(key=lambda r: r.get("start_time_ns") or 0, reverse=True)
    nxt = _encode_cursor(next_tokens)
    return {"enabled": True, "items": items, "cursor": nxt, "has_more": bool(nxt), "errors": errors}


@router.get("/logs/{workspace_id}/traces/{trace_id}")
async def activity_trace(workspace_id: str, trace_id: str) -> Dict[str, Any]:
    from app.providers import context as pctx

    ws = await asyncio.to_thread(store.get_workspace, workspace_id)
    if not await asyncio.to_thread(store.workspace_key, workspace_id):
        raise AuthError("This workspace has no usable Google credentials.", 409, "no_key")
    with use_workspace(workspace_id):
        ctx = await asyncio.to_thread(pctx.context_for_workspace, workspace_id)
        detail = await obs.trace_detail(trace_id, hide_private=False, ctx=ctx)
    root = detail.get("root") or {}
    ref = (root.get("attributes") or {}).get("enduser.id")
    actor = (await asyncio.to_thread(_people)).get(ref) if ref else None
    return {**detail, "actor": actor or ({"ref": ref, "status": "unknown"} if ref else None),
            "workspace": {"id": ws.get("id"), "name": ws.get("name")}}
