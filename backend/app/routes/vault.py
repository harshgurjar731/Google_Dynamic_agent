"""The Settings → Vault API plus the read-only lookups builds and tool forms use: whether
a credential exists and would resolve, candidate entries, and tool requirements. Routes
marked admin check ``X-Vault-Token`` only when ``VAULT_ADMIN_TOKEN`` is set, on top of
the RBAC permission. A ``ref`` may be an id or a name."""
import asyncio
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.config import settings
from app.vault import crypto, guard, store

router = APIRouter(prefix="/vault", tags=["vault"])
_admin = [Depends(guard.require_admin)]

GENERATE_KEY_INSTRUCTIONS = [
    "Put this key FIRST in the backend's VAULT_MASTER_KEYS, followed by every key already in use (comma separated). "
    "If the vault uses the generated key file, add the contents of backend/vault_key.secret after it.",
    "Restart the backend (and the workflow worker).",
    "Choose 'Re-encrypt with the newest key' here.",
    "Once no entry is on an old key, remove the old keys from VAULT_MASTER_KEYS.",
]


class SecretCreate(BaseModel):
    name: str = Field(min_length=2, max_length=64)
    value: str = Field(max_length=store.MAX_VALUE_CHARS)
    label: Optional[str] = None
    kind: str = "api_key"
    service: str = ""
    description: str = ""
    sensitive: Optional[bool] = None
    tags: List[str] = Field(default_factory=list)
    allowed_consumers: List[str] = Field(default_factory=list)
    expires_at: Optional[str] = None
    origin: str = "settings"
    origin_ref: Optional[str] = None


class SecretUpdate(BaseModel):
    label: Optional[str] = None
    service: Optional[str] = None
    description: Optional[str] = None
    sensitive: Optional[bool] = None
    tags: Optional[List[str]] = None
    allowed_consumers: Optional[List[str]] = None
    disabled: Optional[bool] = None
    kind: Optional[str] = None
    expires_at: Optional[str] = None
    clear_expiry: bool = False


class ValueBody(BaseModel):
    value: str = Field(max_length=store.MAX_VALUE_CHARS)


class RollbackBody(BaseModel):
    version: int = Field(ge=1)


async def _call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc) or "Vault entry not found.")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except store.VaultError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except crypto.VaultCryptoError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except store.VaultUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


def _flags() -> Dict[str, Any]:
    return {"enabled": bool(settings.VAULT_ENABLED), "allow_reveal": bool(settings.VAULT_ALLOW_REVEAL),
            "admin_token_required": guard.required(), "env_fallback": bool(settings.VAULT_ENV_FALLBACK)}


def _overview() -> Dict[str, Any]:
    return {"secrets": store.list_secrets(), "kinds": store.KINDS, "summary": store.summary(),
            "key": store.key_status(), **_flags()}


@router.get("")
async def overview() -> Dict[str, Any]:
    return await _call(_overview)


@router.post("/secrets", status_code=201, dependencies=_admin)
async def create_secret(body: SecretCreate) -> Dict[str, Any]:
    data = body.model_dump()
    name, value = data.pop("name"), data.pop("value")
    return await _call(store.create_secret, name, value, **data)


@router.get("/secrets/{ref}")
async def get_secret(ref: str) -> Dict[str, Any]:
    entry = await _call(store.get_secret, ref)
    if entry is None:
        raise HTTPException(status_code=404, detail="Vault entry not found.")
    return entry


@router.patch("/secrets/{ref}", dependencies=_admin)
async def update_secret(ref: str, body: SecretUpdate) -> Dict[str, Any]:
    data = body.model_dump(exclude_unset=True)
    clear = data.pop("clear_expiry", False)
    expires = data.pop("expires_at", None)
    kwargs: Dict[str, Any] = {k: v for k, v in data.items() if v is not None}
    if clear:
        kwargs["expires_at"] = None
    elif expires:
        kwargs["expires_at"] = expires
    return await _call(store.update_secret, ref, **kwargs)


@router.put("/secrets/{ref}/value", dependencies=_admin)
async def set_value(ref: str, body: ValueBody) -> Dict[str, Any]:
    return await _call(store.set_value, ref, body.value)


@router.post("/secrets/{ref}/reveal", dependencies=_admin)
async def reveal(ref: str) -> Dict[str, Any]:
    return {"value": await _call(store.reveal, ref)}


@router.get("/secrets/{ref}/versions")
async def versions(ref: str) -> Dict[str, Any]:
    return {"versions": await _call(store.versions, ref)}


@router.post("/secrets/{ref}/rollback", dependencies=_admin)
async def rollback(ref: str, body: RollbackBody) -> Dict[str, Any]:
    return await _call(store.rollback, ref, body.version)


@router.delete("/secrets/{ref}", dependencies=_admin)
async def delete_secret(ref: str) -> Dict[str, Any]:
    entry = await _call(store.get_secret, ref)
    if entry is None:
        raise HTTPException(status_code=404, detail="Vault entry not found.")
    await _call(store.delete_secret, ref)
    return {"deleted": {"id": entry["id"], "name": entry["name"]}}


def _names(raw: Optional[str]) -> List[str]:
    return [n.strip() for n in (raw or "").split(",") if n.strip()]


@router.get("/status")
async def status(names: str = "", consumer: Optional[str] = None) -> Dict[str, Any]:
    return {"secrets": await _call(store.status, _names(names), consumer)}


def _env_set(env: Any, name: str) -> bool:
    if not isinstance(env, dict):
        return False
    value = (env.get("secrets") or env).get(name) if isinstance(env.get("secrets"), dict) else env.get(name)
    if isinstance(value, dict):
        return bool(value.get("set") or value.get("present"))
    return bool(value)


@router.get("/tool-requirements")
async def tool_requirements(tools: str = "") -> Dict[str, Any]:
    from app.services.tool_resolver import tool_resolver

    wanted = [t.split("@", 1)[0] for t in _names(tools)]
    listing = {t.get("name"): t for t in await tool_resolver.list_tools()} if wanted else {}
    out, missing = [], []
    for name in wanted:
        tool = listing.get(name)
        secrets = list(((tool or {}).get("spec") or {}).get("secrets") or (tool or {}).get("secrets") or [])
        secret_names = [s.get("name") if isinstance(s, dict) else str(s) for s in secrets]
        vault_status = await _call(store.status, secret_names, f"tool:{name}") if secret_names else {}
        env = {}
        if settings.VAULT_ENV_FALLBACK and secret_names:
            try:
                env = await tool_resolver.secrets_status(secret_names)
            except Exception:  # noqa: BLE001 - the Tool Service may be down; the vault answer stands
                env = {}
        rows = []
        for s in secret_names:
            st = vault_status.get(s) or {}
            if st.get("usable"):
                source = "vault"
            elif _env_set(env, s):
                source = "environment"
            else:
                source = None
                missing.append(s)
            rows.append({"name": s, "source": source, "reason": st.get("reason"),
                         "id": st.get("id"), "label": st.get("label")})
        out.append({"tool": name, "known": tool is not None, "secrets": rows})
    return {"tools": out, "missing": sorted(set(missing))}


@router.get("/candidates")
async def candidates(name: str, service: Optional[str] = None, label: Optional[str] = None, kind: Optional[str] = None,
                     limit: int = Query(5, ge=1, le=20)) -> Dict[str, Any]:
    return {"candidates": await _call(store.candidates, name, service, label, kind, limit)}


@router.get("/audit")
async def audit(secret_id: Optional[str] = None, action: Optional[str] = None,
                limit: int = Query(200, ge=1, le=1000)) -> Dict[str, Any]:
    return {"events": await _call(store.audit_log, secret_id, action, limit)}


@router.post("/rotate-key", dependencies=_admin)
async def rotate_key() -> Dict[str, Any]:
    return await _call(store.rotate_master_key)


@router.post("/generate-key", dependencies=_admin)
async def generate_key() -> Dict[str, Any]:
    return {"key": crypto.generate_key(), "instructions": GENERATE_KEY_INSTRUCTIONS}
