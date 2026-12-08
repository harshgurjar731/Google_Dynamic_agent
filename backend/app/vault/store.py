"""Vault storage and logic.

Create/read/update/delete of entries, per-consumer resolution of values for code at
run time, status checks, matching requirements to entries (build prerequisites),
master-key rotation and the audit log. Every function is synchronous; async callers
use ``to_thread``. Only ``resolve`` and ``reveal`` ever return a sensitive value.
Workspace scoping applies through ``auth/scoping.py``. Datetimes are naive UTC.
"""
from __future__ import annotations

import fnmatch
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse

from app.config import settings
from app.vault import crypto
from app.vault.models import VaultAuditEvent, VaultSecret, VaultSecretVersion

logger = logging.getLogger(__name__)

KINDS: Dict[str, Dict[str, Any]] = {
    "api_key": {"label": "API key", "sensitive": True, "placeholder": "sk-…"},
    "token": {"label": "Access token", "sensitive": True, "placeholder": "token"},
    "password": {"label": "Password", "sensitive": True, "placeholder": "password"},
    "username": {"label": "Username", "sensitive": False, "placeholder": "service-user"},
    "url": {"label": "URL", "sensitive": False, "placeholder": "https://api.example.com"},
    "connection_string": {"label": "Connection string", "sensitive": True,
                          "placeholder": "postgresql://user:pass@host:5432/db"},
    "client_id": {"label": "OAuth client id", "sensitive": False, "placeholder": "client id"},
    "client_secret": {"label": "OAuth client secret", "sensitive": True, "placeholder": "client secret"},
    "certificate": {"label": "Certificate / private key", "sensitive": True,
                    "placeholder": "-----BEGIN CERTIFICATE-----"},
    "config": {"label": "Setting", "sensitive": False, "placeholder": "value"},
    "other": {"label": "Other secret", "sensitive": True, "placeholder": "value"},
}
ORIGINS = ("settings", "build", "connector", "import")

NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
MAX_VALUE_CHARS = 16384
EXPIRING_SOON_DAYS = 14
_SINGLE_LINE = ("api_key", "token", "client_secret", "password")
_STOP_WORDS = {"api", "key", "the", "url", "token", "secret", "base", "a", "an", "of", "for", "and", "to"}


class VaultError(ValueError):
    """A message for the user."""


class VaultUnavailable(RuntimeError):
    """The database is not available."""


@dataclass
class Resolution:
    values: Dict[str, str] = field(default_factory=dict)
    problems: Dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------- helpers
def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _naive(dt: Any) -> Optional[datetime]:
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except ValueError:
            raise VaultError("The expiry date is not a valid date.")
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() + "Z" if dt else None


def _session():
    from app.database import SessionLocal

    if SessionLocal is None:
        raise VaultUnavailable("The database is not available.")
    return SessionLocal()


def _enabled() -> bool:
    return bool(getattr(settings, "VAULT_ENABLED", True))


def normalise_name(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(text or "")).strip("_").upper()
    s = re.sub(r"_+", "_", s)
    if not s or not s[0].isalpha():
        s = "S_" + s
    return s[:64]


def _check_name(name: str) -> str:
    name = (name or "").strip()
    if not NAME_RE.match(name):
        raise VaultError("Names use capital letters, digits and underscores, start with a letter and have "
                         "2 to 64 characters (for example OPENWEATHER_API_KEY).")
    return name


def _check_kind(kind: str) -> str:
    kind = (kind or "api_key").strip()
    if kind not in KINDS:
        raise VaultError(f"Unknown kind '{kind}'.")
    return kind


def _check_value(kind: str, value: Any) -> str:
    if value is None:
        raise VaultError("Enter a value.")
    value = str(value).strip()
    if not value:
        raise VaultError("Enter a value.")
    if len(value) > MAX_VALUE_CHARS:
        raise VaultError(f"The value is too long (at most {MAX_VALUE_CHARS} characters).")
    if kind == "url":
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https", "ws", "wss") or not parsed.netloc:
            raise VaultError("Enter a full URL starting with http://, https://, ws:// or wss://.")
    if kind == "certificate" and "-----BEGIN" not in value:
        raise VaultError("A certificate or key starts with a -----BEGIN line.")
    if kind in _SINGLE_LINE and ("\n" in value or "\r" in value):
        raise VaultError("This kind of value is a single line; remove the line breaks.")
    return value


def _hint(value: str, sensitive: bool) -> str:
    if sensitive:
        return "••••" + value[-4:] if len(value) >= 12 else "••••"
    return value[:200]


def _find(db, ref: str) -> Optional[VaultSecret]:
    if not ref:
        return None
    row = db.get(VaultSecret, ref)
    if row is None:
        row = db.query(VaultSecret).filter(VaultSecret.name == ref).first()
    return row


def _require(db, ref: str) -> VaultSecret:
    row = _find(db, ref)
    if row is None:
        raise VaultError("No vault entry with that name.")
    return row


def _audit(db, action: str, row: Optional[VaultSecret] = None, *, name: Optional[str] = None, actor: str = "user",
           consumer: Optional[str] = None, outcome: str = "ok", detail: Optional[str] = None) -> None:
    db.add(VaultAuditEvent(action=action, secret_id=row.id if row is not None else None,
                           secret_name=row.name if row is not None else name, actor=actor or "user",
                           consumer=consumer, outcome=outcome, detail=detail))


def _status(row: VaultSecret, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or _now()
    expires = _naive(row.expires_at)
    if row.disabled:
        state = "disabled"
    elif expires is not None and expires <= now:
        state = "expired"
    else:
        state = "active"
    expiring_soon = bool(state == "active" and expires is not None and expires - now <= timedelta(days=EXPIRING_SOON_DAYS))
    reminder = int(getattr(settings, "VAULT_ROTATION_REMINDER_DAYS", 0) or 0)
    changed = _naive(row.value_changed_at) or _naive(row.created_at)
    rotation_due = bool(reminder > 0 and changed is not None and now - changed >= timedelta(days=reminder))
    old_key = False
    if row.ciphertext and row.key_id:
        try:
            old_key = row.key_id != crypto.primary_key_id()
        except Exception:  # noqa: BLE001
            old_key = False
    return {"status": state, "expiring_soon": expiring_soon, "rotation_due": rotation_due, "old_key": old_key}


def _to_dict(row: VaultSecret, now: Optional[datetime] = None) -> Dict[str, Any]:
    st = _status(row, now)
    return {
        "id": row.id, "name": row.name, "label": row.label or row.name, "kind": row.kind,
        "kind_label": KINDS.get(row.kind, {}).get("label", row.kind), "service": row.service or "",
        "description": row.description or "", "sensitive": bool(row.sensitive), "tags": list(row.tags or []),
        "allowed_consumers": list(row.allowed_consumers or []), "hint": row.hint, "has_value": bool(row.ciphertext),
        "version": row.version or 1, "disabled": bool(row.disabled), "expires_at": _iso(_naive(row.expires_at)),
        "value_changed_at": _iso(_naive(row.value_changed_at)), "last_used_at": _iso(_naive(row.last_used_at)),
        "last_used_by": row.last_used_by, "use_count": row.use_count or 0, "origin": row.origin or "settings",
        "origin_ref": row.origin_ref, "key_id": row.key_id, "created_at": _iso(_naive(row.created_at)),
        "updated_at": _iso(_naive(row.updated_at)), **st,
    }


# --------------------------------------------------------------------------- reads
def list_secrets() -> List[Dict[str, Any]]:
    db = _session()
    try:
        now = _now()
        rows = db.query(VaultSecret).order_by(VaultSecret.service, VaultSecret.name).all()
        return [_to_dict(r, now) for r in rows]
    finally:
        db.close()


def get_secret(ref: str) -> Optional[Dict[str, Any]]:
    db = _session()
    try:
        row = _find(db, ref)
        if row is None:
            return None
        out = _to_dict(row)
        used = (db.query(VaultAuditEvent.consumer).filter(VaultAuditEvent.secret_id == row.id,
                                                         VaultAuditEvent.action == "use",
                                                         VaultAuditEvent.consumer.isnot(None))
                .distinct().limit(50).all())
        out["used_by"] = sorted({u[0] for u in used if u[0]})
        return out
    finally:
        db.close()


def summary() -> Dict[str, int]:
    items = list_secrets()
    return {
        "total": len(items),
        "active": sum(1 for i in items if i["status"] == "active"),
        "expired": sum(1 for i in items if i["status"] == "expired"),
        "disabled": sum(1 for i in items if i["status"] == "disabled"),
        "attention": sum(1 for i in items if i["status"] == "expired" or i["expiring_soon"] or i["rotation_due"]),
        "on_old_key": sum(1 for i in items if i["old_key"]),
    }


def catalogue() -> List[Dict[str, Any]]:
    """What a prompt may see: never a sensitive value."""
    if not _enabled():
        return []
    try:
        items = list_secrets()
    except VaultUnavailable:
        return []
    out = []
    for i in items:
        entry = {"name": i["name"], "label": i["label"], "kind": i["kind"], "service": i["service"],
                 "usable": i["status"] == "active" and i["has_value"], "tags": i["tags"]}
        if not i["sensitive"]:
            entry["value"] = i["hint"]
        out.append(entry)
    return out


# --------------------------------------------------------------------------- writes
def create_secret(name: str, value: str, *, kind: str = "api_key", label: Optional[str] = None, service: str = "",
                  description: str = "", sensitive: Optional[bool] = None, tags: Optional[Iterable[str]] = None,
                  allowed_consumers: Optional[Iterable[str]] = None, expires_at: Any = None,
                  origin: str = "settings", origin_ref: Optional[str] = None, actor: str = "user") -> Dict[str, Any]:
    if not _enabled():
        raise VaultError("The vault is switched off (VAULT_ENABLED).")
    name = _check_name(name)
    kind = _check_kind(kind)
    value = _check_value(kind, value)
    if origin not in ORIGINS:
        raise VaultError(f"Unknown origin '{origin}'.")
    if sensitive is None:
        sensitive = bool(KINDS[kind]["sensitive"])
    if expires_at is None:
        days = int(getattr(settings, "VAULT_DEFAULT_EXPIRY_DAYS", 0) or 0)
        expires = _now() + timedelta(days=days) if days > 0 else None
    else:
        expires = _naive(expires_at)
    db = _session()
    try:
        from app.auth.context import unscoped

        with unscoped():
            clash = db.query(VaultSecret.id).filter(VaultSecret.name == name).first()
        if clash is not None:
            raise VaultError(f"An entry named {name} already exists — change its value instead.")
        row = VaultSecret(name=name, label=(label or "").strip() or name.replace("_", " ").title(), kind=kind,
                          service=(service or "").strip(), description=description or "", sensitive=bool(sensitive),
                          tags=[str(t) for t in (tags or [])],
                          allowed_consumers=[str(c) for c in (allowed_consumers or [])], expires_at=expires,
                          origin=origin, origin_ref=origin_ref, version=1, value_changed_at=_now())
        db.add(row)
        db.flush()
        row.ciphertext = crypto.encrypt(value, row.id, 1)
        row.key_id = crypto.primary_key_id()
        row.hint = _hint(value, bool(sensitive))
        _audit(db, "create", row, actor=actor)
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def update_secret(ref: str, *, label: Optional[str] = None, service: Optional[str] = None,
                  description: Optional[str] = None, sensitive: Optional[bool] = None,
                  tags: Optional[Iterable[str]] = None, allowed_consumers: Optional[Iterable[str]] = None,
                  disabled: Optional[bool] = None, expires_at: Any = ..., kind: Optional[str] = None,
                  actor: str = "user") -> Dict[str, Any]:
    """Metadata only. ``expires_at=None`` clears the expiry; ``...`` leaves it unchanged."""
    db = _session()
    try:
        row = _require(db, ref)
        if label is not None:
            row.label = label.strip() or row.name.replace("_", " ").title()
        if service is not None:
            row.service = service.strip()
        if description is not None:
            row.description = description
        if kind is not None:
            row.kind = _check_kind(kind)
        if tags is not None:
            row.tags = [str(t) for t in tags]
        if allowed_consumers is not None:
            row.allowed_consumers = [str(c) for c in allowed_consumers]
        if disabled is not None:
            row.disabled = bool(disabled)
        if expires_at is not ...:
            row.expires_at = _naive(expires_at)
        if sensitive is not None and bool(sensitive) != bool(row.sensitive):
            row.sensitive = bool(sensitive)
            if row.ciphertext:
                try:
                    row.hint = _hint(crypto.decrypt(row.ciphertext, row.id), row.sensitive)
                except crypto.VaultCryptoError:
                    row.hint = "••••"
        _audit(db, "update", row, actor=actor)
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _trim_versions(db, row: VaultSecret) -> None:
    keep = max(0, int(getattr(settings, "VAULT_VERSION_HISTORY", 5) or 0))
    olds = (db.query(VaultSecretVersion).filter(VaultSecretVersion.secret_id == row.id)
            .order_by(VaultSecretVersion.version.desc()).all())
    for old in olds[keep:]:
        db.delete(old)


def _store_value(db, row: VaultSecret, value: str) -> None:
    if row.ciphertext:
        db.add(VaultSecretVersion(secret_id=row.id, version=row.version or 1, ciphertext=row.ciphertext,
                                  key_id=row.key_id, hint=row.hint))
    row.version = (row.version or 1) + 1
    row.ciphertext = crypto.encrypt(value, row.id, row.version)
    row.key_id = crypto.primary_key_id()
    row.hint = _hint(value, bool(row.sensitive))
    row.value_changed_at = _now()
    db.flush()
    _trim_versions(db, row)


def set_value(ref: str, value: str, actor: str = "user") -> Dict[str, Any]:
    db = _session()
    try:
        row = _require(db, ref)
        value = _check_value(row.kind, value)
        _store_value(db, row, value)
        _audit(db, "set_value", row, actor=actor, detail=f"version {row.version}")
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def versions(ref: str) -> List[Dict[str, Any]]:
    db = _session()
    try:
        row = _require(db, ref)
        out = [{"version": row.version or 1, "hint": row.hint, "key_id": row.key_id, "current": True,
                "created_at": _iso(_naive(row.value_changed_at))}]
        olds = (db.query(VaultSecretVersion).filter(VaultSecretVersion.secret_id == row.id)
                .order_by(VaultSecretVersion.version.desc()).all())
        out += [{"version": v.version, "hint": v.hint, "key_id": v.key_id, "current": False,
                 "created_at": _iso(_naive(v.created_at))} for v in olds]
        return out
    finally:
        db.close()


def rollback(ref: str, version: int, actor: str = "user") -> Dict[str, Any]:
    """Restore an old value as a new version, so the rollback can itself be undone."""
    db = _session()
    try:
        row = _require(db, ref)
        old = (db.query(VaultSecretVersion).filter(VaultSecretVersion.secret_id == row.id,
                                                   VaultSecretVersion.version == int(version)).first())
        if old is None:
            raise VaultError(f"Version {version} is not kept any more.")
        try:
            value = crypto.decrypt(old.ciphertext, row.id)
        except crypto.VaultCryptoError as exc:
            raise VaultError(str(exc))
        _store_value(db, row, value)
        _audit(db, "rollback", row, actor=actor, detail=f"restored version {version} as {row.version}")
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def delete_secret(ref: str, actor: str = "user") -> bool:
    db = _session()
    try:
        row = _find(db, ref)
        if row is None:
            return False
        db.query(VaultSecretVersion).filter(VaultSecretVersion.secret_id == row.id).delete(synchronize_session=False)
        _audit(db, "delete", row, actor=actor)
        db.delete(row)
        db.commit()
        return True
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def reveal(ref: str, actor: str = "user") -> str:
    db = _session()
    try:
        row = _require(db, ref)
        if row.sensitive and not getattr(settings, "VAULT_ALLOW_REVEAL", False):
            _audit(db, "reveal", row, actor=actor, outcome="denied", detail="revealing is switched off")
            db.commit()
            raise PermissionError("Revealing sensitive values is switched off (VAULT_ALLOW_REVEAL). "
                                  "Replace the value instead if you no longer have it.")
        if not row.ciphertext:
            raise VaultError("This entry has no value.")
        value = crypto.decrypt(row.ciphertext, row.id)
        _audit(db, "reveal", row, actor=actor)
        db.commit()
        return value
    finally:
        db.close()


# --------------------------------------------------------------------------- resolution
def _consumer_allowed(patterns: Iterable[str], consumer: Optional[str]) -> bool:
    patterns = [p for p in (patterns or []) if p]
    if not patterns:
        return True
    base = (consumer or "").split("@", 1)[0]
    for p in patterns:
        if p.endswith("*"):
            if base.startswith(p[:-1]):
                return True
        elif fnmatch.fnmatchcase(base, p) or base == p:
            return True
    return False


def resolve(names: Iterable[str], consumer: Optional[str] = None, actor: str = "runtime") -> Resolution:
    """Values for code at run time. Never raises."""
    wanted = [n for n in dict.fromkeys(names or []) if n]
    res = Resolution()
    if not wanted:
        return res
    if not _enabled():
        res.problems = {n: "missing" for n in wanted}
        return res
    try:
        db = _session()
    except VaultUnavailable:
        res.problems = {n: "missing" for n in wanted}
        return res
    audit_use = bool(getattr(settings, "VAULT_AUDIT_USE", True))
    done: set = set()
    try:
        now = _now()
        for name in wanted:
            row = _find(db, name)
            if row is None or not row.ciphertext:
                res.problems[name] = "missing"
            else:
                st = _status(row, now)["status"]
                if st != "active":
                    res.problems[name] = st
                elif not _consumer_allowed(row.allowed_consumers, consumer):
                    res.problems[name] = "denied"
                    _audit(db, "denied", row, actor=actor, consumer=consumer, outcome="denied")
                else:
                    try:
                        res.values[name] = crypto.decrypt(row.ciphertext, row.id)
                        row.last_used_at = now
                        row.last_used_by = consumer
                        row.use_count = (row.use_count or 0) + 1
                        if audit_use:
                            _audit(db, "use", row, actor=actor, consumer=consumer)
                    except crypto.VaultCryptoError as exc:
                        res.problems[name] = "error"
                        _audit(db, "use", row, actor=actor, consumer=consumer, outcome="error", detail=str(exc))
            done.add(name)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - resolution never breaks execution
        logger.warning("Vault resolution failed: %s", exc)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        for name in wanted:
            if name not in done:
                res.problems[name] = "error"
    finally:
        db.close()
    return res


def status(names: Iterable[str], consumer: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """Whether each name would resolve, without decrypting."""
    wanted = [n for n in dict.fromkeys(names or []) if n]
    empty = {"exists": False, "usable": False, "id": None, "label": None, "kind": None, "service": None, "flags": {}}
    if not _enabled():
        return {n: {**empty, "reason": "vault_off"} for n in wanted}
    try:
        db = _session()
    except VaultUnavailable:
        return {n: {**empty, "reason": "unavailable"} for n in wanted}
    try:
        now = _now()
        out: Dict[str, Dict[str, Any]] = {}
        for name in wanted:
            row = _find(db, name)
            if row is None or not row.ciphertext:
                out[name] = {**empty, "reason": "missing"}
                if row is not None:
                    out[name].update({"exists": True, "id": row.id, "label": row.label, "kind": row.kind,
                                      "service": row.service})
                continue
            st = _status(row, now)
            reason = st["status"] if st["status"] != "active" else (
                "ok" if _consumer_allowed(row.allowed_consumers, consumer) else "denied")
            out[name] = {"exists": True, "usable": reason == "ok", "reason": reason, "id": row.id,
                         "label": row.label, "kind": row.kind, "service": row.service,
                         "flags": {k: st[k] for k in ("expiring_soon", "rotation_due", "old_key")}}
        return out
    except Exception as exc:  # noqa: BLE001
        logger.warning("Vault status failed: %s", exc)
        return {n: {**empty, "reason": "unavailable"} for n in wanted}
    finally:
        db.close()


def _words(text: str) -> set:
    return {w for w in re.split(r"[^a-z0-9]+", (text or "").lower()) if w and w not in _STOP_WORDS}


def candidates(name: str, service: Optional[str] = None, label: Optional[str] = None, kind: Optional[str] = None,
               limit: int = 5) -> List[Dict[str, Any]]:
    try:
        items = list_secrets()
    except VaultUnavailable:
        return []
    want_words = _words(name) | _words(label or "") | _words(service or "")
    svc = (service or "").strip().lower()
    scored = []
    for i in items:
        if i["name"] == name:
            score = 1.0
        elif svc and (i["service"] or "").strip().lower() == svc:
            score = 0.8 if kind and i["kind"] == kind else 0.6
        else:
            have = _words(i["name"]) | _words(i["label"]) | _words(i["service"])
            if not want_words or not have:
                continue
            overlap = len(want_words & have) / max(len(want_words), 1)
            score = 0.5 * overlap + (0.1 if kind and i["kind"] == kind else 0.0)
        if score < 0.3:
            continue
        usable = i["status"] == "active" and i["has_value"]
        scored.append({"id": i["id"], "name": i["name"], "label": i["label"], "kind": i["kind"],
                       "service": i["service"], "usable": usable, "score": round(score, 3)})
    scored.sort(key=lambda c: (-c["score"], not c["usable"], c["name"]))
    return scored[: max(1, int(limit))]


# --------------------------------------------------------------------------- keys and audit
def key_status() -> Dict[str, Any]:
    out = crypto.key_status()
    try:
        out["on_old_key"] = summary()["on_old_key"]
    except Exception:  # noqa: BLE001
        out["on_old_key"] = None
    return out


def rotate_master_key(actor: str = "user") -> Dict[str, Any]:
    db = _session()
    rotated, failed = 0, []
    try:
        primary = crypto.primary_key_id()
        for row in db.query(VaultSecret).all():
            try:
                if row.ciphertext:
                    row.ciphertext = crypto.rotate(row.ciphertext)
                    row.key_id = primary
                for v in db.query(VaultSecretVersion).filter(VaultSecretVersion.secret_id == row.id).all():
                    v.ciphertext = crypto.rotate(v.ciphertext)
                    v.key_id = primary
                rotated += 1
            except crypto.VaultCryptoError:
                failed.append(row.name)
        _audit(db, "rotate_key", None, name=None, actor=actor,
               detail=f"rotated {rotated}; unreadable: {', '.join(failed) or 'none'}")
        db.commit()
        return {"rotated": rotated, "failed": failed, "primary_key_id": primary}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def audit_log(secret_id: Optional[str] = None, action: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    db = _session()
    try:
        q = db.query(VaultAuditEvent)
        if secret_id:
            row = _find(db, secret_id)
            q = q.filter(VaultAuditEvent.secret_id == (row.id if row is not None else secret_id))
        if action:
            acts = [a.strip() for a in action.split(",") if a.strip()]
            if acts:
                q = q.filter(VaultAuditEvent.action.in_(acts))
        rows = q.order_by(VaultAuditEvent.at.desc()).limit(max(1, min(int(limit or 200), 1000))).all()
        return [{"id": r.id, "at": _iso(_naive(r.at)), "action": r.action, "secret_id": r.secret_id,
                 "secret_name": r.secret_name, "actor": r.actor, "consumer": r.consumer, "outcome": r.outcome,
                 "detail": r.detail} for r in rows]
    finally:
        db.close()


def purge_audit() -> int:
    """Apply ``VAULT_AUDIT_RETENTION_DAYS`` (0 keeps events forever). Never fails."""
    try:
        days = int(getattr(settings, "VAULT_AUDIT_RETENTION_DAYS", 0) or 0)
        if days <= 0:
            return 0
        db = _session()
        try:
            cutoff = datetime.now(timezone.utc) - timedelta(days=days)
            n = db.query(VaultAuditEvent).filter(VaultAuditEvent.at < cutoff).delete(synchronize_session=False)
            db.commit()
            return int(n or 0)
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Vault audit purge skipped: %s", exc)
        return 0
