"""The auth data layer: accounts, sessions, workspaces and their encrypted Google
credentials, roles, memberships, invite and reset links, sign-in protection and the
audit log.

Every function opens its own session and returns plain dicts. Errors a person can act
on are raised as ``AuthError(message, status, code)``; the UI shows the messages.
Every audit write clears the principal cache, so a sign-out, disable or role change
takes effect on the very next request despite the 10 s cache. Datetimes are naive UTC.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, Iterator, List, Optional, Tuple

from sqlalchemy import func, or_

from app.auth import config as acfg
from app.auth import passwords
from app.auth import permissions as perms
from app.auth.context import Principal, unscoped
from app.auth.models import Admin, AuditEvent, AuthSession, AuthToken, Membership, Role, User, Workspace

logger = logging.getLogger(__name__)

PLATFORM = "platform"
AUTH_ACTIONS = ("login", "logout", "logout_all", "session_revoke", "password_change", "password_reset",
                "invite_accept", "switch_workspace")
GENERIC_LOGIN_ERROR = "The email or password is incorrect."
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
_NAME_MAX = 120
_KEY_TTL = 60.0
_PRINCIPAL_TTL = 10.0
_PRINCIPAL_MAX = 20_000
_IP_MAX = 10_000
_SEEN_EVERY = 60


class AuthError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "invalid"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


# --------------------------------------------------------------------------- helpers
def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() + "Z" if dt else None


@contextmanager
def _db() -> Iterator[Any]:
    from app.database import SessionLocal

    if SessionLocal is None:
        raise AuthError("The database is unavailable.", 503, "unavailable")
    with unscoped():
        db = SessionLocal()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


def _email(value: Any) -> str:
    email = str(value or "").strip().lower()
    if len(email) > 254 or not _EMAIL_RE.match(email):
        raise AuthError("Enter a valid email address.", 422, "email")
    return email


def _name(value: Any, default: str = "") -> str:
    name = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(name) > _NAME_MAX:
        raise AuthError(f"Use at most {_NAME_MAX} characters for the name.", 422, "invalid")
    return name or default


def _policy(password: str, email: str = "", name: str = "", admin: bool = False) -> None:
    try:
        passwords.check_policy(password, email=email, name=name, admin=admin)
    except passwords.PasswordPolicyError as exc:
        raise AuthError(str(exc), 422, "password")


def _perms_of(role: Optional[Role]) -> List[str]:
    if role is None:
        return []
    try:
        return perms.clean_permissions(json.loads(role.permissions or "[]"))
    except (TypeError, ValueError):
        return []


# --------------------------------------------------------------------------- audit
_principals: Dict[str, Tuple[float, Optional[Principal]]] = {}
_principals_lock = threading.Lock()


def _clear_principals() -> None:
    with _principals_lock:
        _principals.clear()


def _actor() -> Tuple[Optional[str], Optional[str], Optional[str]]:
    from app.auth.context import current_principal

    p = current_principal()
    if p is None:
        return "system", None, None
    return p.kind, p.id, p.email


def _audit(db, action: str, *, target_type: Optional[str] = None, target_id: Optional[str] = None,
           workspace_id: Optional[str] = None, outcome: str = "ok", detail: Any = None, ip: Optional[str] = None,
           actor: Optional[Tuple[Optional[str], Optional[str], Optional[str]]] = None) -> None:
    kind, aid, email = actor or _actor()
    db.add(AuditEvent(actor_kind=kind, actor_id=aid, actor_email=email, action=action, target_type=target_type,
                      target_id=target_id, workspace_id=workspace_id, outcome=outcome, detail=detail, ip=ip))
    _clear_principals()


def audit(action: str, **kw: Any) -> None:
    """A standalone audit event. Never raises."""
    try:
        with _db() as db:
            _audit(db, action, **kw)
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not write audit event %s: %s", action, exc)


def _event_dict(e: AuditEvent) -> Dict[str, Any]:
    return {"id": e.id, "at": _iso(e.at), "actor_kind": e.actor_kind, "actor_id": e.actor_id,
            "actor_email": e.actor_email, "action": e.action, "target_type": e.target_type, "target_id": e.target_id,
            "workspace_id": e.workspace_id, "outcome": e.outcome, "detail": e.detail, "ip": e.ip}


def audit_log(limit: int = 100, offset: int = 0, action: Optional[str] = None, actor: Optional[str] = None,
              target_id: Optional[str] = None, workspace_id: Optional[str] = None) -> Dict[str, Any]:
    limit = max(1, min(int(limit or 100), 500))
    with _db() as db:
        q = db.query(AuditEvent)
        if action == "auth":
            q = q.filter(or_(*[AuditEvent.action.like(f"%{a}") for a in AUTH_ACTIONS]))
        elif action:
            q = q.filter(AuditEvent.action == action)
        if actor:
            q = q.filter(or_(AuditEvent.actor_id == actor, AuditEvent.actor_email == actor.lower()))
        if target_id:
            q = q.filter(AuditEvent.target_id == target_id)
        if workspace_id:
            q = q.filter(AuditEvent.workspace_id == workspace_id)
        total = q.count()
        rows = q.order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).offset(max(0, int(offset or 0))).limit(limit).all()
        return {"items": [_event_dict(e) for e in rows], "total": total, "limit": limit, "offset": offset}


def _subject_info(db, kind: Optional[str], sid: Optional[str]) -> Optional[Dict[str, Any]]:
    if not sid:
        return None
    model = {"user": User, "admin": Admin, "workspace": Workspace, "role": Role}.get(kind or "")
    if model is None:
        return None
    row = db.get(model, sid)
    if row is None:
        return None
    return {"id": row.id, "name": getattr(row, "name", None), "email": getattr(row, "email", None),
            "status": getattr(row, "status", None)}


def audit_event(event_id: int) -> Dict[str, Any]:
    with _db() as db:
        e = db.get(AuditEvent, int(event_id))
        if e is None:
            raise AuthError("That event no longer exists.", 404, "not_found")
        out = _event_dict(e)
        out["actor"] = _subject_info(db, e.actor_kind, e.actor_id)
        out["target"] = _subject_info(db, e.target_type, e.target_id)
        conds = []
        if e.actor_id:
            conds.append(AuditEvent.actor_id == e.actor_id)
        if e.target_id:
            conds.append(AuditEvent.target_id == e.target_id)
        related = []
        if conds:
            related = (db.query(AuditEvent).filter(or_(*conds), AuditEvent.id != e.id)
                       .order_by(AuditEvent.at.desc()).limit(10).all())
        out["related"] = [_event_dict(r) for r in related]
        older = db.query(func.max(AuditEvent.id)).filter(AuditEvent.id < e.id).scalar()
        newer = db.query(func.min(AuditEvent.id)).filter(AuditEvent.id > e.id).scalar()
        out["older_id"], out["newer_id"] = older, newer
        return out


# --------------------------------------------------------------------------- roles
def _role_dict(db, r: Role, counts: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    if counts is None:
        members = db.query(func.count(Membership.id)).filter(Membership.role_id == r.id).scalar() or 0
    else:
        members = counts.get(r.id, 0)
    return {"id": r.id, "name": r.name, "description": r.description or "", "permissions": _perms_of(r),
            "system": bool(r.system_key), "system_key": r.system_key, "members": int(members),
            "created_at": _iso(r.created_at), "updated_at": _iso(r.updated_at)}


def ensure_system_roles() -> int:
    updated = 0
    with _db() as db:
        for sr in perms.SYSTEM_ROLES:
            row = db.query(Role).filter(Role.system_key == sr.key).first()
            want = json.dumps(sorted(sr.permissions))
            if row is None:
                clash = db.query(Role).filter(func.lower(Role.name) == sr.name.lower(), Role.system_key.is_(None)).first()
                if clash is not None:
                    clash.name = f"{clash.name} (custom)"
                    db.flush()
                db.add(Role(name=sr.name, description=sr.description, permissions=want, system_key=sr.key,
                            created_by="system"))
                updated += 1
            elif row.permissions != want or row.name != sr.name or row.description != sr.description:
                row.name, row.description, row.permissions = sr.name, sr.description, want
                updated += 1
        db.commit()
    return updated


def list_roles() -> List[Dict[str, Any]]:
    order = {sr.key: i for i, sr in enumerate(perms.SYSTEM_ROLES)}
    with _db() as db:
        counts = dict(db.query(Membership.role_id, func.count(Membership.id)).group_by(Membership.role_id).all())
        rows = db.query(Role).all()
        rows.sort(key=lambda r: (0, order.get(r.system_key, 99), "") if r.system_key else (1, 0, r.name.lower()))
        return [_role_dict(db, r, counts) for r in rows]


def get_role(role_id: str) -> Dict[str, Any]:
    with _db() as db:
        r = db.get(Role, role_id)
        if r is None:
            raise AuthError("That role no longer exists.", 404, "not_found")
        return _role_dict(db, r)


def _role_fields(db, name: Any, permissions: Any, exclude_id: Optional[str] = None) -> Tuple[str, List[str]]:
    name = _name(name)
    if not name:
        raise AuthError("Give the role a name.", 422, "invalid")
    keys = perms.clean_permissions(permissions)
    if not keys:
        raise AuthError("Choose at least one permission.", 422, "permissions")
    q = db.query(Role).filter(func.lower(Role.name) == name.lower())
    if exclude_id:
        q = q.filter(Role.id != exclude_id)
    if q.first() is not None:
        raise AuthError(f"A role named “{name}” already exists.", 409, "duplicate")
    return name, keys


def create_role(name: str, permissions: List[str], description: str = "") -> Dict[str, Any]:
    with _db() as db:
        name, keys = _role_fields(db, name, permissions)
        r = Role(name=name, description=description or "", permissions=json.dumps(keys), created_by=_actor()[2])
        db.add(r)
        db.flush()
        _audit(db, "role_create", target_type="role", target_id=r.id, detail={"name": name, "permissions": keys})
        db.commit()
        return _role_dict(db, r)


def update_role(role_id: str, name: Optional[str] = None, permissions: Optional[List[str]] = None,
                description: Optional[str] = None) -> Dict[str, Any]:
    with _db() as db:
        r = db.get(Role, role_id)
        if r is None:
            raise AuthError("That role no longer exists.", 404, "not_found")
        if r.system_key:
            raise AuthError("Built-in roles cannot be changed. Duplicate it to make your own.", 409, "system_role")
        new_name, keys = _role_fields(db, name if name is not None else r.name,
                                      permissions if permissions is not None else _perms_of(r), exclude_id=r.id)
        r.name, r.permissions = new_name, json.dumps(keys)
        if description is not None:
            r.description = description
        _audit(db, "role_update", target_type="role", target_id=r.id, detail={"name": new_name, "permissions": keys})
        db.commit()
        return _role_dict(db, r)


def delete_role(role_id: str, reassign_to: Optional[str] = None) -> Dict[str, Any]:
    with _db() as db:
        r = db.get(Role, role_id)
        if r is None:
            raise AuthError("That role no longer exists.", 404, "not_found")
        if r.system_key:
            raise AuthError("Built-in roles cannot be deleted.", 409, "system_role")
        members = db.query(Membership).filter(Membership.role_id == r.id).all()
        if members:
            if not reassign_to:
                raise AuthError(f"{len(members)} membership(s) use this role. Choose a role to move them to first.",
                                409, "in_use")
            target = db.get(Role, reassign_to)
            if target is None or target.id == r.id:
                raise AuthError("Choose another existing role to move the members to.", 422, "reassign")
            for m in members:
                m.role_id = target.id
        _audit(db, "role_delete", target_type="role", target_id=r.id,
               detail={"name": r.name, "reassigned": len(members), "to": reassign_to})
        db.delete(r)
        db.commit()
        return {"deleted": True, "reassigned": len(members)}


# --------------------------------------------------------------------------- workspaces
_key_cache: Dict[str, Tuple[float, Optional[str]]] = {}
_key_lock = threading.Lock()


def workspace_key(ws: str) -> Optional[str]:
    """The decrypted credential text, ``"platform"`` for ``key_source=platform``, or None
    when the workspace is disabled or has no credential. Cached 60 s."""
    if not ws:
        return None
    now = time.monotonic()
    with _key_lock:
        hit = _key_cache.get(ws)
        if hit and now - hit[0] < _KEY_TTL:
            return hit[1]
    value: Optional[str] = None
    try:
        with _db() as db:
            w = db.get(Workspace, ws)
            if w is not None and not w.disabled:
                if (w.key_source or "stored") == PLATFORM:
                    value = PLATFORM
                elif w.key_ciphertext:
                    from app.auth import workspace_credentials as wc

                    try:
                        value = wc.decrypt(w.key_ciphertext, w.id)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Workspace %s credential could not be decrypted: %s", ws, type(exc).__name__)
                        value = None
    except AuthError:
        return None
    with _key_lock:
        _key_cache[ws] = (now, value)
    return value


def _forget_key(ws: Optional[str]) -> None:
    with _key_lock:
        if ws:
            _key_cache.pop(ws, None)
        else:
            _key_cache.clear()
    try:
        from app.dependencies import forget_workspace_client

        forget_workspace_client(ws)
    except Exception as exc:  # noqa: BLE001
        logger.debug("forget_workspace_client(%s): %s", ws, exc)


def workspace_provider_settings(ws: str) -> Dict[str, Any]:
    return {}


def _platform_identity() -> Tuple[str, str]:
    try:
        from app.providers.google import credentials as gcreds

        fp = gcreds.platform_fingerprint()
        email = gcreds.platform_email() or "platform credentials"
    except Exception as exc:  # noqa: BLE001
        logger.info("Platform credentials not readable yet: %s", exc)
        return "", "platform credentials"
    local = email.split("@", 1)[0]
    return fp, f"{local}@… (platform)" if "@" in email else email


def ensure_default_workspace() -> Optional[str]:
    from app.auth import scoping

    with _db() as db:
        w = db.query(Workspace).filter(Workspace.is_default.is_(True)).first()
        if os.getenv("APP_WORKSPACE_ID"):
            # a per-workspace worker only looks the Default workspace up
            ws_id = w.id if w is not None else None
            scoping.set_default_workspace(ws_id)
            return ws_id
        fp, hint = _platform_identity()
        if w is None:
            name = "Default"
            if db.query(Workspace).filter(Workspace.name == name).first() is not None:
                name = "Default workspace"
            w = Workspace(name=name, description="The platform's own workspace (platform credentials).",
                          key_source=PLATFORM, key_fingerprint=fp or None, key_hint=hint,
                          key_status="valid" if fp else "unverified", is_default=True, created_by="system")
            db.add(w)
            db.flush()
            _audit(db, "workspace_create", target_type="workspace", target_id=w.id, workspace_id=w.id,
                   detail={"name": name, "default": True}, actor=("system", None, None))
        else:
            if w.key_source != PLATFORM:
                w.key_source = PLATFORM
            if fp and w.key_fingerprint != fp:
                w.key_fingerprint, w.key_hint, w.key_status = fp, hint, "valid"
                w.key_checked_at = _now()
            elif not fp and w.key_status != "valid":
                w.key_status = "unverified"
        db.commit()
        ws_id = w.id
    scoping.set_default_workspace(ws_id)
    _forget_key(ws_id)
    return ws_id


def _ws_dict(db, w: Workspace, members: Optional[int] = None) -> Dict[str, Any]:
    if members is None:
        members = db.query(func.count(Membership.id)).filter(Membership.workspace_id == w.id).scalar() or 0
    return {"id": w.id, "name": w.name, "description": w.description or "", "key_source": w.key_source or "stored",
            "key_hint": w.key_hint, "key_fingerprint": (w.key_fingerprint or "")[:12] or None,
            "key_version": w.key_version or 1, "key_status": w.key_status, "key_checked_at": _iso(w.key_checked_at),
            "key_error": w.key_error, "key_rotated_at": _iso(w.key_rotated_at), "is_default": bool(w.is_default),
            "disabled": bool(w.disabled), "members": int(members), "created_at": _iso(w.created_at),
            "updated_at": _iso(w.updated_at)}


def list_workspaces() -> List[Dict[str, Any]]:
    with _db() as db:
        counts = dict(db.query(Membership.workspace_id, func.count(Membership.id)).group_by(Membership.workspace_id).all())
        rows = db.query(Workspace).order_by(Workspace.is_default.desc(), Workspace.name).all()
        return [_ws_dict(db, w, counts.get(w.id, 0)) for w in rows]


def get_workspace(ws: str) -> Dict[str, Any]:
    from app.auth import scoping

    with _db() as db:
        w = db.get(Workspace, ws)
        if w is None:
            raise AuthError("That workspace no longer exists.", 404, "not_found")
        out = _ws_dict(db, w)
    out["data"] = scoping.count_rows(ws)
    return out


def _check_new_key(db, credentials: Any, exclude_ws: Optional[str] = None):
    from app.auth import workspace_credentials as wc

    text = wc.normalise(credentials or "")
    if not text:
        raise AuthError("Enter the workspace's service-account key.", 422, "key_missing")
    fp = wc.fingerprint(text)
    q = db.query(Workspace).filter(Workspace.key_fingerprint == fp)
    if exclude_ws:
        q = q.filter(Workspace.id != exclude_ws)
    other = q.first()
    if other is not None:
        if (other.key_source or "") == PLATFORM:
            raise AuthError("This is the platform's own key. Choose “use platform credentials” instead.", 409,
                            "duplicate_key")
        raise AuthError(f"This key is already used by the workspace “{other.name}”.", 409, "duplicate_key")
    platform_fp, _ = _platform_identity()
    if platform_fp and fp == platform_fp:
        raise AuthError("This is the platform's own key. Choose “use platform credentials” instead.", 409,
                        "duplicate_key")
    check = wc.verify(text)
    if not check.ok:
        status = 503 if check.status in ("unreachable", "rate_limited", "error") else 422
        raise AuthError(check.message, status, f"key_{check.status}")
    return text, fp, wc.hint(text), check


def check_key(credentials: Any) -> Dict[str, Any]:
    """The "Test key" button: verify without saving."""
    from app.auth import workspace_credentials as wc

    text = wc.normalise(credentials or "")
    if not text:
        raise AuthError("Enter the workspace's service-account key.", 422, "key_missing")
    c = wc.verify(text)
    return {"ok": c.ok, "status": c.status, "message": c.message, "models": c.models, "hint": wc.hint(text)}


def create_workspace(name: str, credentials: Any = None, description: str = "", use_platform: bool = False) -> Dict[str, Any]:
    from app.auth import workspace_credentials as wc

    with _db() as db:
        name = _name(name)
        if not name:
            raise AuthError("Give the workspace a name.", 422, "invalid")
        if db.query(Workspace).filter(func.lower(Workspace.name) == name.lower()).first() is not None:
            raise AuthError(f"A workspace named “{name}” already exists.", 409, "duplicate")
        if use_platform:
            fp, hint = _platform_identity()
            w = Workspace(name=name, description=description or "", key_source=PLATFORM, key_fingerprint=None,
                          key_hint=hint, key_status="valid", key_checked_at=_now(), created_by=_actor()[2])
            db.add(w)
            db.flush()
        else:
            text, fp, hint, check = _check_new_key(db, credentials)
            w = Workspace(name=name, description=description or "", key_source="stored", key_version=1,
                          key_fingerprint=fp, key_hint=hint, key_status="valid", key_checked_at=_now(),
                          created_by=_actor()[2])
            db.add(w)
            db.flush()
            w.key_ciphertext = wc.encrypt(text, w.id, 1)
        _audit(db, "workspace_create", target_type="workspace", target_id=w.id, workspace_id=w.id,
               detail={"name": name, "key_source": w.key_source})
        db.commit()
        return _ws_dict(db, w, 0)


def update_workspace(ws: str, name: Optional[str] = None, description: Optional[str] = None,
                     disabled: Optional[bool] = None) -> Dict[str, Any]:
    with _db() as db:
        w = db.get(Workspace, ws)
        if w is None:
            raise AuthError("That workspace no longer exists.", 404, "not_found")
        if name is not None:
            new = _name(name)
            if not new:
                raise AuthError("Give the workspace a name.", 422, "invalid")
            clash = db.query(Workspace).filter(func.lower(Workspace.name) == new.lower(), Workspace.id != ws).first()
            if clash is not None:
                raise AuthError(f"A workspace named “{new}” already exists.", 409, "duplicate")
            w.name = new
        if description is not None:
            w.description = description
        if disabled is not None:
            if w.is_default and disabled:
                raise AuthError("The Default workspace cannot be disabled.", 409, "default")
            w.disabled = bool(disabled)
        _audit(db, "workspace_update", target_type="workspace", target_id=w.id, workspace_id=w.id,
               detail={"name": name, "disabled": disabled})
        db.commit()
        out = _ws_dict(db, w)
    _forget_key(ws)
    return out


def recheck_key(ws: str) -> Dict[str, Any]:
    from app.auth import workspace_credentials as wc

    key = workspace_key(ws)
    with _db() as db:
        w = db.get(Workspace, ws)
        if w is None:
            raise AuthError("That workspace no longer exists.", 404, "not_found")
        if (w.key_source or "") == PLATFORM:
            fp, hint = _platform_identity()
            w.key_status = "valid" if fp else "unverified"
            w.key_error = None
        elif not key:
            w.key_status, w.key_error = "invalid", "No credential is stored for this workspace."
        else:
            c = wc.verify(key)
            if c.ok:
                w.key_status, w.key_error = "valid", None
            elif c.status == "invalid":
                w.key_status, w.key_error = "invalid", c.message
            else:
                w.key_error = c.message
        w.key_checked_at = _now()
        _audit(db, "workspace_key_check", target_type="workspace", target_id=w.id, workspace_id=w.id,
               detail={"status": w.key_status})
        db.commit()
        out = _ws_dict(db, w)
    _forget_key(ws)
    return out


def mark_key_invalid(ws: Optional[str], message: str) -> None:
    """Google answered 401/403 or ``invalid_grant`` mid-request."""
    if not ws:
        return
    try:
        with _db() as db:
            w = db.get(Workspace, ws)
            if w is None or w.key_status == "invalid":
                return
            w.key_status, w.key_error, w.key_checked_at = "invalid", (message or "")[:500], _now()
            _audit(db, "workspace_key_invalid", target_type="workspace", target_id=w.id, workspace_id=w.id,
                   outcome="failed", detail={"message": (message or "")[:500]}, actor=("system", None, None))
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not mark the key of workspace %s invalid: %s", ws, exc)
    _forget_key(ws)


def rotate_key(ws: str, credentials: Any, allow_other_workspace: bool = False) -> Dict[str, Any]:
    from app.auth import workspace_credentials as wc

    old = workspace_key(ws)
    with _db() as db:
        w = db.get(Workspace, ws)
        if w is None:
            raise AuthError("That workspace no longer exists.", 404, "not_found")
        if w.is_default or (w.key_source or "") == PLATFORM:
            raise AuthError("The Default workspace uses the platform credentials; change them on the Settings page.",
                            409, "default")
        text, fp, hint, _check = _check_new_key(db, credentials, exclude_ws=ws)
        same = wc.same_workspace(old, text) if old and old != PLATFORM else None
        if same is False and not allow_other_workspace:
            raise AuthError("This key belongs to a different Google Cloud project. The workspace's existing agents, "
                            "libraries and conversations would become unreachable. Confirm to use it anyway.",
                            409, "other_workspace")
        w.key_version = (w.key_version or 1) + 1
        w.key_ciphertext = wc.encrypt(text, w.id, w.key_version)
        w.key_source, w.key_fingerprint, w.key_hint = "stored", fp, hint
        w.key_status, w.key_error, w.key_checked_at, w.key_rotated_at = "valid", None, _now(), _now()
        _audit(db, "workspace_rotate_key", target_type="workspace", target_id=w.id, workspace_id=w.id,
               detail={"version": w.key_version, "same_project": same})
        db.commit()
        out = _ws_dict(db, w)
    out["same_project"] = same
    _forget_key(ws)
    return out


def delete_workspace(ws: str) -> Dict[str, Any]:
    from app.auth import scoping

    with _db() as db:
        w = db.get(Workspace, ws)
        if w is None:
            raise AuthError("That workspace no longer exists.", 404, "not_found")
        if w.is_default:
            raise AuthError("The Default workspace cannot be deleted.", 409, "default")
        members = db.query(func.count(Membership.id)).filter(Membership.workspace_id == ws).scalar() or 0
        if members:
            raise AuthError(f"{members} user(s) still belong to this workspace. Remove them first.", 409, "memberships")
    data = scoping.count_rows(ws)
    if data:
        listed = ", ".join(f"{n} in {t}" for t, n in sorted(data.items()))
        raise AuthError(f"This workspace still owns data ({listed}). Disable it instead, so nothing is lost.",
                        409, "has_data")
    with _db() as db:
        w = db.get(Workspace, ws)
        now = _now()
        for s in db.query(AuthSession).filter(AuthSession.workspace_id == ws, AuthSession.revoked_at.is_(None)).all():
            s.revoked_at = now
        _audit(db, "workspace_delete", target_type="workspace", target_id=ws, workspace_id=ws,
               detail={"name": w.name if w else None})
        if w is not None:
            db.delete(w)
        db.commit()
    _forget_key(ws)
    return {"deleted": True}


def workspace_members(ws: str) -> List[Dict[str, Any]]:
    with _db() as db:
        rows = (db.query(Membership, User, Role).join(User, User.id == Membership.user_id)
                .outerjoin(Role, Role.id == Membership.role_id).filter(Membership.workspace_id == ws)
                .order_by(User.email).all())
        return [{"user_id": u.id, "email": u.email, "name": u.name, "status": u.status, "role_id": m.role_id,
                 "role_name": r.name if r else None} for m, u, r in rows]


# --------------------------------------------------------------------------- users
def _memberships_of(db, user_id: str) -> List[Dict[str, Any]]:
    rows = (db.query(Membership, Workspace, Role).join(Workspace, Workspace.id == Membership.workspace_id)
            .outerjoin(Role, Role.id == Membership.role_id).filter(Membership.user_id == user_id)
            .order_by(Workspace.name).all())
    return [{"workspace_id": w.id, "workspace_name": w.name, "workspace_disabled": bool(w.disabled),
             "role_id": m.role_id, "role_name": r.name if r else None} for m, w, r in rows]


def _user_dict(db, u: User, memberships: bool = True) -> Dict[str, Any]:
    out = {"id": u.id, "email": u.email, "name": u.name or "", "status": u.status,
           "must_change_password": bool(u.must_change_password), "locked": bool(u.locked_until and u.locked_until > _now()),
           "locked_until": _iso(u.locked_until), "failed_logins": u.failed_logins or 0,
           "last_login_at": _iso(u.last_login_at), "last_workspace_id": u.last_workspace_id,
           "created_at": _iso(u.created_at), "updated_at": _iso(u.updated_at)}
    if memberships:
        out["memberships"] = _memberships_of(db, u.id)
    return out


def list_users(q: Optional[str] = None, workspace_id: Optional[str] = None, status: Optional[str] = None,
               include_deleted: bool = False) -> List[Dict[str, Any]]:
    with _db() as db:
        query = db.query(User)
        if not include_deleted:
            query = query.filter(User.status != "deleted")
        if status:
            query = query.filter(User.status == status)
        if q:
            like = f"%{q.strip().lower()}%"
            query = query.filter(or_(func.lower(User.email).like(like), func.lower(User.name).like(like)))
        if workspace_id:
            query = query.filter(User.id.in_(db.query(Membership.user_id).filter(Membership.workspace_id == workspace_id)))
        return [_user_dict(db, u) for u in query.order_by(User.email).all()]


def _pending_link(db, kind: str, sid: str) -> Optional[Dict[str, Any]]:
    t = (db.query(AuthToken).filter(AuthToken.subject_kind == kind, AuthToken.subject_id == sid,
                                    AuthToken.used_at.is_(None), AuthToken.expires_at > _now())
         .order_by(AuthToken.created_at.desc()).first())
    return {"kind": t.kind, "expires_at": _iso(t.expires_at)} if t else None


def get_user(user_id: str) -> Dict[str, Any]:
    with _db() as db:
        u = db.get(User, user_id)
        if u is None:
            raise AuthError("That user no longer exists.", 404, "not_found")
        out = _user_dict(db, u)
        out["active_sessions"] = db.query(func.count(AuthSession.id)).filter(
            AuthSession.kind == "user", AuthSession.subject_id == u.id, AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > _now()).scalar() or 0
        out["pending_link"] = _pending_link(db, "user", u.id)
        out["password_changed_at"] = _iso(u.password_changed_at)
        return out


def _apply_memberships(db, user: User, memberships: List[Dict[str, Any]]) -> None:
    wanted: Dict[str, str] = {}
    for m in memberships or []:
        ws, role = (m or {}).get("workspace_id"), (m or {}).get("role_id")
        if not ws or not role:
            raise AuthError("Each membership needs a workspace and a role.", 422, "memberships")
        if db.get(Workspace, ws) is None:
            raise AuthError("One of the workspaces no longer exists.", 404, "not_found")
        if db.get(Role, role) is None:
            raise AuthError("One of the roles no longer exists.", 404, "not_found")
        wanted[ws] = role
    existing = {m.workspace_id: m for m in db.query(Membership).filter(Membership.user_id == user.id).all()}
    for ws, m in existing.items():
        if ws not in wanted:
            db.delete(m)
        elif m.role_id != wanted[ws]:
            m.role_id = wanted[ws]
    for ws, role in wanted.items():
        if ws not in existing:
            db.add(Membership(user_id=user.id, workspace_id=ws, role_id=role, created_by=_actor()[2]))
    if user.last_workspace_id and user.last_workspace_id not in wanted:
        user.last_workspace_id = next(iter(wanted), None)


def _link(kind: str, token: str) -> str:
    return f"/invite/{token}" if kind == "invite" else f"/reset-password/{token}"


def _issue_token(db, kind: str, subject_kind: str, subject_id: str) -> str:
    now = _now()
    for t in db.query(AuthToken).filter(AuthToken.kind == kind, AuthToken.subject_kind == subject_kind,
                                        AuthToken.subject_id == subject_id, AuthToken.used_at.is_(None)).all():
        t.used_at = now  # void earlier unused links of the same kind
    token = passwords.new_token()
    life = timedelta(days=acfg.invite_days()) if kind == "invite" else timedelta(hours=acfg.reset_hours())
    db.add(AuthToken(id=passwords.token_hash(token), kind=kind, subject_kind=subject_kind, subject_id=subject_id,
                     created_by=_actor()[2], expires_at=now + life))
    return token


def create_user(email: str, name: str = "", memberships: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    with _db() as db:
        email = _email(email)
        if db.query(User).filter(User.email == email).first() is not None:
            raise AuthError("A user with this email already exists.", 409, "duplicate")
        u = User(email=email, name=_name(name), status="invited", created_by=_actor()[2])
        db.add(u)
        db.flush()
        _apply_memberships(db, u, memberships or [])
        token = _issue_token(db, "invite", "user", u.id)
        _audit(db, "user_create", target_type="user", target_id=u.id, detail={"email": email})
        db.commit()
        out = _user_dict(db, u)
        out["link"] = _link("invite", token)
        return out


def update_user(user_id: str, name: Optional[str] = None, email: Optional[str] = None) -> Dict[str, Any]:
    with _db() as db:
        u = db.get(User, user_id)
        if u is None or u.status == "deleted":
            raise AuthError("That user no longer exists.", 404, "not_found")
        if name is not None:
            u.name = _name(name)
        if email is not None:
            new = _email(email)
            if new != u.email and db.query(User).filter(User.email == new).first() is not None:
                raise AuthError("A user with this email already exists.", 409, "duplicate")
            u.email = new
        _audit(db, "user_update", target_type="user", target_id=u.id)
        db.commit()
        return _user_dict(db, u)


def set_memberships(user_id: str, memberships: List[Dict[str, Any]]) -> Dict[str, Any]:
    with _db() as db:
        u = db.get(User, user_id)
        if u is None or u.status == "deleted":
            raise AuthError("That user no longer exists.", 404, "not_found")
        _apply_memberships(db, u, memberships)
        _audit(db, "user_memberships", target_type="user", target_id=u.id, detail={"memberships": memberships})
        db.commit()
        return _user_dict(db, u)


def issue_link(user_id: str) -> Dict[str, Any]:
    with _db() as db:
        u = db.get(User, user_id)
        if u is None or u.status == "deleted":
            raise AuthError("That user no longer exists.", 404, "not_found")
        if u.status == "disabled":
            raise AuthError("Enable the account before sending it a link.", 409, "disabled")
        kind = "invite" if u.status == "invited" or not u.password_hash else "reset"
        token = _issue_token(db, kind, "user", u.id)
        _audit(db, f"user_{kind}_link", target_type="user", target_id=u.id)
        db.commit()
        return {"kind": kind, "link": _link(kind, token)}


def _revoke_sessions(db, kind: str, sid: str, keep: Optional[str] = None) -> int:
    now = _now()
    q = db.query(AuthSession).filter(AuthSession.kind == kind, AuthSession.subject_id == sid,
                                     AuthSession.revoked_at.is_(None))
    n = 0
    for s in q.all():
        if keep and s.id == keep:
            continue
        s.revoked_at = now
        n += 1
    return n


def set_user_status(user_id: str, disabled: bool) -> Dict[str, Any]:
    with _db() as db:
        u = db.get(User, user_id)
        if u is None or u.status == "deleted":
            raise AuthError("That user no longer exists.", 404, "not_found")
        if disabled:
            u.status = "disabled"
            _revoke_sessions(db, "user", u.id)
        else:
            u.status = "active" if u.password_hash else "invited"
            u.failed_logins, u.locked_until = 0, None
        _audit(db, "user_disable" if disabled else "user_enable", target_type="user", target_id=u.id)
        db.commit()
        return _user_dict(db, u)


def unlock_user(user_id: str) -> Dict[str, Any]:
    with _db() as db:
        u = db.get(User, user_id)
        if u is None:
            raise AuthError("That user no longer exists.", 404, "not_found")
        u.failed_logins, u.locked_until = 0, None
        _audit(db, "user_unlock", target_type="user", target_id=u.id)
        db.commit()
        return _user_dict(db, u)


def revoke_user_sessions(user_id: str) -> Dict[str, Any]:
    with _db() as db:
        n = _revoke_sessions(db, "user", user_id)
        _audit(db, "user_sessions_revoke", target_type="user", target_id=user_id, detail={"revoked": n})
        db.commit()
        return {"revoked": n}


def delete_user(user_id: str) -> Dict[str, Any]:
    with _db() as db:
        u = db.get(User, user_id)
        if u is None or u.status == "deleted":
            raise AuthError("That user no longer exists.", 404, "not_found")
        db.query(Membership).filter(Membership.user_id == u.id).delete(synchronize_session=False)
        db.query(AuthToken).filter(AuthToken.subject_kind == "user", AuthToken.subject_id == u.id).delete(
            synchronize_session=False)
        db.query(AuthSession).filter(AuthSession.kind == "user", AuthSession.subject_id == u.id).delete(
            synchronize_session=False)
        email = u.email
        if u.last_login_at is None:
            db.delete(u)
            outcome = "deleted"
        else:
            u.status, u.email, u.name = "deleted", f"deleted-{u.id}@deleted.invalid", "Deleted user"
            u.password_hash, u.deleted_at, u.last_workspace_id = None, _now(), None
            outcome = "anonymised"
        _audit(db, "user_delete", target_type="user", target_id=user_id, detail={"email": email, "result": outcome})
        db.commit()
        return {"deleted": True, "result": outcome}


# --------------------------------------------------------------------------- admins
def _admin_dict(db, a: Admin) -> Dict[str, Any]:
    return {"id": a.id, "email": a.email, "name": a.name or "", "status": a.status,
            "must_change_password": bool(a.must_change_password),
            "locked": bool(a.locked_until and a.locked_until > _now()), "last_login_at": _iso(a.last_login_at),
            "created_at": _iso(a.created_at), "pending_link": _pending_link(db, "admin", a.id)}


def ensure_bootstrap_admin() -> Optional[str]:
    with _db() as db:
        if db.query(Admin).count() > 0:
            return None
    email, password, name = acfg.bootstrap_admin()
    if not email or not password:
        logger.warning("No platform admin exists. Set ADMIN_EMAIL and ADMIN_INITIAL_PASSWORD and restart, or run "
                       "`python -m app.auth.cli create-admin --email you@example.com`.")
        return None
    try:
        email = _email(email)
        _policy(password, email, name, admin=True)
    except AuthError as exc:
        logger.error("The bootstrap admin was not created: %s", exc.message)
        return None
    with _db() as db:
        a = Admin(email=email, name=_name(name, "Platform admin"), password_hash=passwords.hash_password(password),
                  status="active", must_change_password=True, password_changed_at=_now(), created_by="bootstrap")
        db.add(a)
        db.flush()
        _audit(db, "admin_create", target_type="admin", target_id=a.id, detail={"email": email, "bootstrap": True},
               actor=("system", None, None))
        db.commit()
        logger.info("Created the first platform admin %s (must change password at first sign-in)", email)
        return a.id


def create_admin_with_password(email: str, password: str, name: str = "") -> Dict[str, Any]:
    email = _email(email)
    name = _name(name, "Platform admin")
    _policy(password, email, name, admin=True)
    with _db() as db:
        a = db.query(Admin).filter(Admin.email == email).first()
        created = a is None
        if a is None:
            a = Admin(email=email, created_by="cli")
            db.add(a)
        a.name = name
        a.password_hash = passwords.hash_password(password)
        a.status, a.must_change_password, a.failed_logins, a.locked_until = "active", True, 0, None
        a.password_changed_at = _now()
        db.flush()
        if not created:
            _revoke_sessions(db, "admin", a.id)
        _audit(db, "admin_create" if created else "admin_password_reset", target_type="admin", target_id=a.id,
               detail={"email": email, "via": "cli"}, actor=("system", None, "cli"))
        db.commit()
        return _admin_dict(db, a)


def list_admins() -> List[Dict[str, Any]]:
    with _db() as db:
        return [_admin_dict(db, a) for a in db.query(Admin).order_by(Admin.email).all()]


def create_admin(email: str, name: str = "") -> Dict[str, Any]:
    with _db() as db:
        email = _email(email)
        if db.query(Admin).filter(Admin.email == email).first() is not None:
            raise AuthError("An admin with this email already exists.", 409, "duplicate")
        a = Admin(email=email, name=_name(name), status="invited", created_by=_actor()[2])
        db.add(a)
        db.flush()
        token = _issue_token(db, "invite", "admin", a.id)
        _audit(db, "admin_create", target_type="admin", target_id=a.id, detail={"email": email})
        db.commit()
        out = _admin_dict(db, a)
        out["link"] = _link("invite", token)
        return out


def _active_admins(db) -> int:
    return db.query(func.count(Admin.id)).filter(Admin.status == "active").scalar() or 0


def update_admin(admin_id: str, name: Optional[str] = None, disabled: Optional[bool] = None) -> Dict[str, Any]:
    kind, me, _ = _actor()
    with _db() as db:
        a = db.get(Admin, admin_id)
        if a is None:
            raise AuthError("That admin no longer exists.", 404, "not_found")
        if name is not None:
            a.name = _name(name)
        if disabled is not None:
            if disabled:
                if kind == "admin" and me == a.id:
                    raise AuthError("You cannot disable your own account.", 409, "self")
                if a.status == "active" and _active_admins(db) <= 1:
                    raise AuthError("This is the last active admin.", 409, "last_admin")
                a.status = "disabled"
                _revoke_sessions(db, "admin", a.id)
            else:
                a.status = "active" if a.password_hash else "invited"
                a.failed_logins, a.locked_until = 0, None
        _audit(db, "admin_update", target_type="admin", target_id=a.id, detail={"disabled": disabled})
        db.commit()
        return _admin_dict(db, a)


def admin_link(admin_id: str) -> Dict[str, Any]:
    with _db() as db:
        a = db.get(Admin, admin_id)
        if a is None:
            raise AuthError("That admin no longer exists.", 404, "not_found")
        if a.status == "disabled":
            raise AuthError("Enable the account before sending it a link.", 409, "disabled")
        kind = "invite" if a.status == "invited" or not a.password_hash else "reset"
        token = _issue_token(db, kind, "admin", a.id)
        _audit(db, f"admin_{kind}_link", target_type="admin", target_id=a.id)
        db.commit()
        return {"kind": kind, "link": _link(kind, token)}


def delete_admin(admin_id: str) -> Dict[str, Any]:
    kind, me, _ = _actor()
    with _db() as db:
        a = db.get(Admin, admin_id)
        if a is None:
            raise AuthError("That admin no longer exists.", 404, "not_found")
        if kind == "admin" and me == a.id:
            raise AuthError("You cannot delete your own account.", 409, "self")
        if a.status == "active" and _active_admins(db) <= 1:
            raise AuthError("This is the last active admin.", 409, "last_admin")
        db.query(AuthSession).filter(AuthSession.kind == "admin", AuthSession.subject_id == a.id).delete(
            synchronize_session=False)
        db.query(AuthToken).filter(AuthToken.subject_kind == "admin", AuthToken.subject_id == a.id).delete(
            synchronize_session=False)
        _audit(db, "admin_delete", target_type="admin", target_id=a.id, detail={"email": a.email})
        db.delete(a)
        db.commit()
        return {"deleted": True}


# --------------------------------------------------------------------------- sign-in
_ip_attempts: Dict[str, Deque[float]] = {}
_ip_lock = threading.Lock()


def _ip_limited(ip: Optional[str]) -> bool:
    if not ip:
        return False
    now = time.monotonic()
    with _ip_lock:
        q = _ip_attempts.get(ip)
        if not q:
            return False
        while q and now - q[0] > acfg.IP_WINDOW_SECONDS:
            q.popleft()
        return len(q) >= acfg.ip_attempts_per_window()


def _ip_failed(ip: Optional[str]) -> None:
    """Only failed attempts count, so an office behind one NAT address can still sign in."""
    if not ip:
        return
    with _ip_lock:
        if len(_ip_attempts) >= _IP_MAX:
            for key in list(_ip_attempts)[:5000]:
                _ip_attempts.pop(key, None)
        _ip_attempts.setdefault(ip, deque()).append(time.monotonic())


def _pick_workspace(db, user: User, preferred: Optional[str] = None) -> Optional[Tuple[Workspace, Membership]]:
    rows = (db.query(Membership, Workspace).join(Workspace, Workspace.id == Membership.workspace_id)
            .filter(Membership.user_id == user.id, Workspace.disabled.is_(False)).order_by(Workspace.name).all())
    if not rows:
        return None
    by_ws = {w.id: (w, m) for m, w in rows}
    for ws in (preferred, user.last_workspace_id):
        if ws and ws in by_ws:
            return by_ws[ws]
    m, w = rows[0]
    return w, m


def _create_session(db, kind: str, subject_id: str, workspace_id: Optional[str], ip: Optional[str],
                    ua: Optional[str]) -> str:
    token = passwords.new_token()
    hours = acfg.admin_max_hours() if kind == "admin" else acfg.user_max_hours()
    now = _now()
    db.add(AuthSession(id=passwords.token_hash(token), public_id=secrets.token_hex(8), kind=kind,
                       subject_id=subject_id, workspace_id=workspace_id, created_at=now, last_seen_at=now,
                       expires_at=now + timedelta(hours=hours), ip=(ip or "")[:64] or None,
                       user_agent=(ua or "")[:300] or None))
    return token


def login(kind: str, email: str, password: str, ip: Optional[str] = None, ua: Optional[str] = None,
          workspace_id: Optional[str] = None) -> Dict[str, Any]:
    if _ip_limited(ip):
        raise AuthError("Too many failed sign-ins from this address. Try again in a few minutes.", 429, "rate_limited")
    model = Admin if kind == "admin" else User
    email_norm = str(email or "").strip().lower()
    with _db() as db:
        acct = db.query(model).filter(model.email == email_norm).first() if email_norm else None
        if acct is None or acct.status == "deleted":
            passwords.verify_password(None, password or "")
            _ip_failed(ip)
            _audit(db, f"{kind}_login", target_type=kind, outcome="failed", detail={"email": email_norm[:254]}, ip=ip,
                   actor=(kind, None, email_norm[:254]))
            db.commit()
            raise AuthError(GENERIC_LOGIN_ERROR, 401, "credentials")
        actor = (kind, acct.id, acct.email)
        now = _now()
        if acct.locked_until and acct.locked_until > now:
            _audit(db, f"{kind}_login", target_type=kind, target_id=acct.id, outcome="denied",
                   detail={"reason": "locked"}, ip=ip, actor=actor)
            db.commit()
            mins = max(1, int((acct.locked_until - now).total_seconds() // 60) + 1)
            raise AuthError(f"This account is locked after too many failed sign-ins. Try again in {mins} minute(s).",
                            423, "locked")
        if not passwords.verify_password(acct.password_hash, password or ""):
            acct.failed_logins = (acct.failed_logins or 0) + 1
            if acct.failed_logins >= acfg.max_failed_logins():
                acct.locked_until = now + timedelta(minutes=acfg.lockout_minutes())
                acct.failed_logins = 0
            _ip_failed(ip)
            _audit(db, f"{kind}_login", target_type=kind, target_id=acct.id, outcome="failed",
                   detail={"reason": "password"}, ip=ip, actor=actor)
            db.commit()
            raise AuthError(GENERIC_LOGIN_ERROR, 401, "credentials")
        if acct.status == "disabled":
            raise AuthError("This account is disabled. Ask an administrator.", 403, "disabled")
        if acct.status == "invited":
            raise AuthError("Finish setting up your account from your invite link first.", 403, "invited")
        ws_id = None
        if kind == "user":
            picked = _pick_workspace(db, acct, workspace_id)
            if picked is None:
                raise AuthError("You do not belong to any enabled workspace. Ask an administrator.", 403,
                                "no_workspace")
            ws_id = picked[0].id
            acct.last_workspace_id = ws_id
        if passwords.needs_rehash(acct.password_hash):
            acct.password_hash = passwords.hash_password(password)
        acct.failed_logins, acct.locked_until, acct.last_login_at = 0, None, now
        token = _create_session(db, kind, acct.id, ws_id, ip, ua)
        _audit(db, f"{kind}_login", target_type=kind, target_id=acct.id, workspace_id=ws_id, ip=ip, actor=actor)
        db.commit()
        return {"token": token, "must_change_password": bool(acct.must_change_password)}


# --------------------------------------------------------------------------- sessions
def _principal_for(db, s: AuthSession) -> Optional[Principal]:
    if s.kind == "admin":
        a = db.get(Admin, s.subject_id)
        if a is None or a.status != "active":
            return None
        return Principal(kind="admin", id=a.id, email=a.email, name=a.name or "", session_id=s.public_id,
                         must_change_password=bool(a.must_change_password))
    u = db.get(User, s.subject_id)
    if u is None or u.status != "active":
        return None
    ws = db.get(Workspace, s.workspace_id) if s.workspace_id else None
    m = None
    if ws is not None and not ws.disabled:
        m = db.query(Membership).filter(Membership.user_id == u.id, Membership.workspace_id == ws.id).first()
    if ws is None or ws.disabled or m is None:
        picked = _pick_workspace(db, u)
        if picked is None:
            return None
        ws, m = picked
        s.workspace_id = ws.id
        u.last_workspace_id = ws.id
        db.commit()
    role = db.get(Role, m.role_id)
    return Principal(kind="user", id=u.id, email=u.email, name=u.name or "", session_id=s.public_id,
                     workspace_id=ws.id, workspace_name=ws.name, role_id=role.id if role else None,
                     role_name=role.name if role else None, permissions=frozenset(_perms_of(role)),
                     must_change_password=bool(u.must_change_password))


def resolve_session(kind: str, token: Optional[str]) -> Optional[Principal]:
    if not token:
        return None
    sid = passwords.token_hash(token)
    key = f"{kind}:{sid}"
    now_m = time.monotonic()
    with _principals_lock:
        hit = _principals.get(key)
        if hit and now_m - hit[0] < _PRINCIPAL_TTL:
            return hit[1]
    try:
        with _db() as db:
            s = db.get(AuthSession, sid)
            if s is None or s.kind != kind or s.revoked_at is not None:
                principal = None
            else:
                now = _now()
                idle = timedelta(minutes=acfg.admin_idle_minutes() if kind == "admin" else acfg.user_idle_minutes())
                if s.expires_at <= now or (s.last_seen_at and now - s.last_seen_at > idle):
                    s.revoked_at = now
                    db.commit()
                    principal = None
                else:
                    principal = _principal_for(db, s)
                    if principal is not None and (s.last_seen_at is None
                                                  or (now - s.last_seen_at).total_seconds() >= _SEEN_EVERY):
                        s.last_seen_at = now
                        db.commit()
    except AuthError:
        return None
    with _principals_lock:
        if len(_principals) > _PRINCIPAL_MAX:
            _principals.clear()
        _principals[key] = (now_m, principal)
    return principal


def logout(kind: str, token: Optional[str]) -> None:
    if not token:
        return
    with _db() as db:
        s = db.get(AuthSession, passwords.token_hash(token))
        if s is not None and s.revoked_at is None:
            s.revoked_at = _now()
            _audit(db, f"{kind}_logout", target_type=kind, target_id=s.subject_id, workspace_id=s.workspace_id)
            db.commit()


def logout_everywhere(principal: Principal, keep_current: bool = False) -> Dict[str, int]:
    with _db() as db:
        keep = None
        if keep_current and principal.session_id:
            row = db.query(AuthSession).filter(AuthSession.public_id == principal.session_id).first()
            keep = row.id if row else None
        n = _revoke_sessions(db, principal.kind, principal.id, keep=keep)
        _audit(db, f"{principal.kind}_logout_all", target_type=principal.kind, target_id=principal.id,
               detail={"revoked": n})
        db.commit()
        return {"revoked": n}


def list_sessions(principal: Principal) -> List[Dict[str, Any]]:
    with _db() as db:
        rows = (db.query(AuthSession).filter(AuthSession.kind == principal.kind, AuthSession.subject_id == principal.id,
                                             AuthSession.revoked_at.is_(None), AuthSession.expires_at > _now())
                .order_by(AuthSession.last_seen_at.desc()).all())
        return [{"id": s.public_id, "current": s.public_id == principal.session_id, "created_at": _iso(s.created_at),
                 "last_seen_at": _iso(s.last_seen_at), "expires_at": _iso(s.expires_at), "ip": s.ip,
                 "user_agent": s.user_agent, "workspace_id": s.workspace_id} for s in rows]


def revoke_session(principal: Principal, public_id: str) -> Dict[str, Any]:
    with _db() as db:
        s = db.query(AuthSession).filter(AuthSession.public_id == public_id, AuthSession.kind == principal.kind,
                                         AuthSession.subject_id == principal.id).first()
        if s is None:
            raise AuthError("That session no longer exists.", 404, "session")
        s.revoked_at = _now()
        _audit(db, f"{principal.kind}_session_revoke", target_type=principal.kind, target_id=principal.id)
        db.commit()
        return {"revoked": True}


def switch_workspace(principal: Principal, workspace_id: str) -> Principal:
    if principal.kind != "user":
        raise AuthError("Admins have no workspace.", 403, "not_member")
    with _db() as db:
        s = db.query(AuthSession).filter(AuthSession.public_id == principal.session_id).first()
        u = db.get(User, principal.id)
        ws = db.get(Workspace, workspace_id)
        m = None
        if ws is not None and not ws.disabled and u is not None:
            m = db.query(Membership).filter(Membership.user_id == u.id, Membership.workspace_id == ws.id).first()
        if s is None or m is None:
            raise AuthError("You are not a member of that workspace.", 403, "not_member")
        s.workspace_id = ws.id
        u.last_workspace_id = ws.id
        _audit(db, "user_switch_workspace", target_type="user", target_id=u.id, workspace_id=ws.id)
        db.commit()
        p = _principal_for(db, s)
    if p is None:
        raise AuthError("Your session ended. Sign in again.", 401, "session")
    return p


def my_workspaces(principal: Principal) -> List[Dict[str, Any]]:
    if principal.kind != "user":
        return []
    with _db() as db:
        return [m for m in _memberships_of(db, principal.id) if not m["workspace_disabled"]]


def change_password(principal: Principal, current: str, new: str) -> Dict[str, Any]:
    model = Admin if principal.kind == "admin" else User
    with _db() as db:
        acct = db.get(model, principal.id)
        if acct is None:
            raise AuthError("Your session ended. Sign in again.", 401, "session")
        if not passwords.verify_password(acct.password_hash, current or ""):
            raise AuthError("The current password is incorrect.", 403, "current_password")
        if passwords.verify_password(acct.password_hash, new or ""):
            raise AuthError("Choose a password different from the current one.", 422, "password")
        _policy(new, acct.email, acct.name or "", admin=principal.kind == "admin")
        acct.password_hash = passwords.hash_password(new)
        acct.must_change_password = False
        acct.password_changed_at = _now()
        keep = None
        if principal.session_id:
            row = db.query(AuthSession).filter(AuthSession.public_id == principal.session_id).first()
            keep = row.id if row else None
        _revoke_sessions(db, principal.kind, acct.id, keep=keep)
        _audit(db, f"{principal.kind}_password_change", target_type=principal.kind, target_id=acct.id)
        db.commit()
        return {"changed": True}


def update_profile(principal: Principal, name: Optional[str] = None) -> Dict[str, Any]:
    model = Admin if principal.kind == "admin" else User
    with _db() as db:
        acct = db.get(model, principal.id)
        if acct is None:
            raise AuthError("Your session ended. Sign in again.", 401, "session")
        if name is not None:
            acct.name = _name(name)
        _audit(db, f"{principal.kind}_profile_update", target_type=principal.kind, target_id=acct.id)
        db.commit()
        return {"id": acct.id, "email": acct.email, "name": acct.name or ""}


# --------------------------------------------------------------------------- links
def _token_row(db, token: str) -> AuthToken:
    t = db.get(AuthToken, passwords.token_hash(token or ""))
    if t is None or t.used_at is not None:
        raise AuthError("This link is not valid any more. Ask for a new one.", 410, "link_invalid")
    if t.expires_at <= _now():
        raise AuthError("This link has expired. Ask for a new one.", 410, "link_expired")
    return t


def link_info(token: str) -> Dict[str, Any]:
    with _db() as db:
        t = _token_row(db, token)
        model = Admin if t.subject_kind == "admin" else User
        acct = db.get(model, t.subject_id)
        if acct is None or acct.status in ("deleted", "disabled"):
            raise AuthError("This link is not valid any more. Ask for a new one.", 410, "link_invalid")
        return {"kind": t.kind, "subject_kind": t.subject_kind, "email": acct.email, "name": acct.name or "",
                "expires_at": _iso(t.expires_at), "min_length": passwords.MIN_ADMIN_LENGTH
                if t.subject_kind == "admin" else passwords.MIN_USER_LENGTH}


def accept_link(token: str, password: str, name: Optional[str] = None, ip: Optional[str] = None,
                ua: Optional[str] = None) -> Dict[str, Any]:
    with _db() as db:
        t = _token_row(db, token)
        kind = t.subject_kind
        model = Admin if kind == "admin" else User
        acct = db.get(model, t.subject_id)
        if acct is None or acct.status in ("deleted", "disabled"):
            raise AuthError("This link is not valid any more. Ask for a new one.", 410, "link_invalid")
        if name is not None and name.strip():
            acct.name = _name(name)
        _policy(password, acct.email, acct.name or "", admin=kind == "admin")
        acct.password_hash = passwords.hash_password(password)
        acct.status = "active"
        acct.must_change_password = False
        acct.failed_logins, acct.locked_until = 0, None
        acct.password_changed_at = _now()
        t.used_at = _now()
        _revoke_sessions(db, kind, acct.id)
        ws_id = None
        if kind == "user":
            picked = _pick_workspace(db, acct)
            if picked is None:
                db.commit()
                raise AuthError("Your password is set, but you do not belong to any enabled workspace yet. "
                                "Ask an administrator.", 403, "no_workspace")
            ws_id = picked[0].id
            acct.last_workspace_id = ws_id
        acct.last_login_at = _now()
        session = _create_session(db, kind, acct.id, ws_id, ip, ua)
        action = "invite_accept" if t.kind == "invite" else "password_reset"
        _audit(db, f"{kind}_{action}", target_type=kind, target_id=acct.id, workspace_id=ws_id, ip=ip,
               actor=(kind, acct.id, acct.email))
        db.commit()
        return {"token": session, "kind": kind, "must_change_password": False}


# --------------------------------------------------------------------------- overview and purge
def overview() -> Dict[str, Any]:
    now = _now()
    day = now - timedelta(hours=24)
    with _db() as db:
        users = dict(db.query(User.status, func.count(User.id)).group_by(User.status).all())
        problems = [{"id": w.id, "name": w.name, "key_status": w.key_status, "key_error": w.key_error}
                    for w in db.query(Workspace).filter(Workspace.key_status.in_(["invalid", "unverified"])).all()]
        logins = db.query(AuditEvent).filter(AuditEvent.at >= day, AuditEvent.action.like("%_login"))
        return {
            "users": {"total": sum(v for k, v in users.items() if k != "deleted"), **users},
            "workspaces": db.query(func.count(Workspace.id)).scalar() or 0,
            "workspaces_with_key_problems": problems,
            "roles": db.query(func.count(Role.id)).scalar() or 0,
            "admins": db.query(func.count(Admin.id)).filter(Admin.status == "active").scalar() or 0,
            "active_sessions": db.query(func.count(AuthSession.id)).filter(AuthSession.revoked_at.is_(None),
                                                                            AuthSession.expires_at > now).scalar() or 0,
            "sign_ins_24h": logins.filter(AuditEvent.outcome == "ok").count(),
            "sign_in_failures_24h": logins.filter(AuditEvent.outcome != "ok").count(),
        }


def purge_expired(days: int = 30) -> Dict[str, int]:
    cutoff = _now() - timedelta(days=days)
    with _db() as db:
        s = db.query(AuthSession).filter(or_(AuthSession.expires_at < cutoff, AuthSession.revoked_at < cutoff)).delete(
            synchronize_session=False)
        t = db.query(AuthToken).filter(or_(AuthToken.expires_at < cutoff, AuthToken.used_at < cutoff)).delete(
            synchronize_session=False)
        db.commit()
        return {"sessions": int(s or 0), "tokens": int(t or 0)}
