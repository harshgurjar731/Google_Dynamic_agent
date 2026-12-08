"""Remote-server row <-> API dict conversion, provider-driven validation of config and
secrets, Brev connection refresh and ``.env`` line parsing.

Secret semantics for the edit form: a non-empty value replaces the stored one, ""
keeps it, None clears it. Secret values are never returned, only their names
(``secrets_set``).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.remote_servers import providers, secrets as secret_box


class ValidationError(ValueError):
    pass


def _loads(text: Optional[str], default: Any) -> Any:
    if not text:
        return default
    try:
        value = json.loads(text)
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def server_config(server: Any) -> Dict[str, Any]:
    cfg = _loads(server.config, {})
    if (server.provider or "mcp_code_endpoint") == "mcp_code_endpoint" and not cfg.get("url") and server.url:
        cfg["url"] = server.url
    return cfg


def server_secrets(server: Any) -> Dict[str, Any]:
    return secret_box.decrypt(server.secrets)


def display_address(provider_id: Optional[str], config: Dict[str, Any]) -> str:
    p = providers.get_provider(provider_id) or {}
    if p.get("transport") == "ssh":
        port = config.get("port") or 22
        return f"ssh://{config.get('username') or ''}@{config.get('host') or ''}:{port}"
    return str(config.get("url") or "")


def to_dict(server: Any, include_check: bool = True) -> Dict[str, Any]:
    provider_id = server.provider or "mcp_code_endpoint"
    p = providers.get_provider(provider_id) or {}
    d: Dict[str, Any] = {
        "id": server.id,
        "name": server.name,
        "url": server.url,
        "description": server.description or "",
        "purpose": server.purpose or "tool",
        "provider": provider_id,
        "provider_label": p.get("label", provider_id),
        "transport": p.get("transport", "http"),
        "config": server_config(server),
        "secrets_set": sorted(server_secrets(server).keys()),
        "last_status": server.last_status,
        "last_checked_at": _iso(server.last_checked_at),
        "created_at": _iso(server.created_at),
        "updated_at": _iso(server.updated_at),
    }
    if include_check:
        d["last_check"] = _loads(server.last_check, {}) or None
    return d


def deployment_to_dict(dep: Any, include_log: bool = True) -> Dict[str, Any]:
    d = {
        "id": dep.id,
        "server_id": dep.server_id,
        "kind": dep.kind,
        "target": dep.target,
        "status": dep.status,
        "options": _loads(dep.options, {}),
        "error": dep.error,
        "created_at": _iso(dep.created_at),
        "finished_at": _iso(dep.finished_at),
    }
    if include_log:
        d["log"] = dep.log or ""
    return d


def _coerce(field: Dict[str, Any], value: Any) -> Any:
    if field.get("type") == "number":
        if value is None or value == "":
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ValidationError(f"{field.get('label', field['key'])} must be a number")
    if isinstance(value, str) and field.get("type") != "textarea":
        return value.strip()
    return value


def _visible(field: Dict[str, Any], values: Dict[str, Any]) -> bool:
    cond = field.get("show_if")
    if not cond:
        return True
    for key, want in cond.items():
        have = values.get(key)
        if isinstance(want, list):
            if have not in want:
                return False
        elif have != want:
            return False
    return True


def normalise(provider_id: str, purpose: str, config: Optional[Dict[str, Any]], secrets: Optional[Dict[str, Any]],
              stored_secrets: Optional[Dict[str, Any]] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    p = providers.get_provider(provider_id)
    if p is None:
        raise ValidationError(f"Unknown provider '{provider_id}'")
    if purpose not in providers.PURPOSES:
        raise ValidationError(f"Unknown purpose '{purpose}'")
    if purpose not in p.get("purposes", []):
        raise ValidationError(f"{p['label']} cannot be used for {providers.PURPOSES[purpose]['label'].lower()}")
    config = dict(config or {})
    fields = p.get("fields", [])
    secret_keys = {f["key"] for f in fields if f.get("secret")}
    # secrets: non-empty replaces, "" keeps, None clears
    merged = {k: v for k, v in (stored_secrets or {}).items() if k in secret_keys}
    for k, v in (secrets or {}).items():
        if k not in secret_keys:
            continue
        if v is None:
            merged.pop(k, None)
        elif v != "":
            merged[k] = v
    clean: Dict[str, Any] = {}
    for f in fields:
        if f.get("secret"):
            continue
        value = config.get(f["key"], f.get("default"))
        clean[f["key"]] = _coerce(f, value)
    # keep provisioning-owned keys the catalog does not list (e.g. a pinned host key)
    for extra in ("host_fingerprint",):
        if config.get(extra):
            clean[extra] = config[extra]
    values = {**clean, **merged}
    for f in fields:
        if f.get("required") and _visible(f, values):
            v = values.get(f["key"])
            if v is None or (isinstance(v, str) and not v.strip()):
                raise ValidationError(f"{f['label']} is required")
    if p.get("provisioned"):
        return clean, merged
    if p.get("transport") == "ssh":
        method = clean.get("auth_method") or "private_key"
        if method == "password" and not merged.get("password"):
            raise ValidationError("Password is required for password authentication")
        if method == "private_key" and not merged.get("private_key"):
            raise ValidationError("Private key is required for key authentication")
    elif p.get("transport") == "http":
        url = str(clean.get("url") or "")
        if not url.startswith(("http://", "https://")):
            raise ValidationError("URL must start with http:// or https://")
    return clean, merged


def update_brev_connection(instance: str, fresh: Dict[str, Any]) -> int:
    """Merge fresh SSH settings into every Brev server for ``instance``; returns the count."""
    from app.database import SessionLocal
    from app.remote_server_model import RemoteServer

    db = SessionLocal()
    try:
        n = 0
        for server in db.query(RemoteServer).filter(RemoteServer.provider == "brev").all():
            cfg = server_config(server)
            if cfg.get("instance_name") != instance:
                continue
            cfg.update({k: v for k, v in fresh.items() if v is not None})
            cfg.pop("host_fingerprint", None)
            server.config = json.dumps(cfg)
            server.url = display_address("brev", cfg)
            n += 1
        db.commit()
        return n
    finally:
        db.close()


def parse_env_lines(text: Optional[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key:
            out[key] = value.strip()
    return out


def env_list(text: Optional[str]) -> List[str]:
    return list(parse_env_lines(text).keys())
