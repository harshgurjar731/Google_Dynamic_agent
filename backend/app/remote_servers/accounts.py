"""Provider accounts: one login shared by every server of a provider.

The Brev CLI login on the backend host and the cloud API credentials (AWS, GCP,
Azure, DigitalOcean): status and instance listings, starting VMs, and encrypted
storage. All blocking; callers use ``asyncio.to_thread``.

Brev tokens are stored only with ``remember`` (so provisioning can log in again
after the CLI session expires); cloud credentials are always stored (there is
nowhere else to keep them). Logout also forgets the stored token, otherwise
provisioning would quietly log back in. Accounts are platform-wide: one row per
provider, not workspace-scoped.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.remote_servers import brev, cloud, providers, secrets as secret_box


class AccountError(ValueError):
    pass


def account_providers() -> List[Dict[str, Any]]:
    return [p for p in providers.PROVIDERS if p.get("account")]


def _require(provider_id: str) -> Dict[str, Any]:
    p = providers.get_provider(provider_id)
    if not p or not p.get("account"):
        raise AccountError(f"'{provider_id}' has no provider account")
    return p


def _stored(provider_id: str) -> Dict[str, Any]:
    from app.database import SessionLocal
    from app.remote_server_model import ProviderAccount

    db = SessionLocal()
    try:
        row = db.query(ProviderAccount).filter(ProviderAccount.provider == provider_id).first()
        return secret_box.decrypt(row.secrets) if row is not None else {}
    finally:
        db.close()


def _store(provider_id: str, values: Optional[Dict[str, Any]]) -> None:
    from app.database import SessionLocal
    from app.remote_server_model import ProviderAccount

    db = SessionLocal()
    try:
        row = db.query(ProviderAccount).filter(ProviderAccount.provider == provider_id).first()
        if not values:
            if row is not None:
                db.delete(row)
        else:
            if row is None:
                row = ProviderAccount(provider=provider_id)
                db.add(row)
            row.secrets = secret_box.encrypt(values)
            row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.commit()
    finally:
        db.close()


def remembered_token(provider_id: str) -> Optional[str]:
    return _stored(provider_id).get("token") or None


def _settings(p: Dict[str, Any], values: Dict[str, Any]) -> Dict[str, Any]:
    fields = p["account"].get("fields", [])
    return {f["key"]: values.get(f["key"]) for f in fields if not f.get("secret") and values.get(f["key"]) not in (None, "")}


def _brev_status() -> Dict[str, Any]:
    result: Dict[str, Any] = {"identity": None, "org": None, "orgs": [], "instances": [], "state": "logged_in", "detail": None}
    try:
        insts = brev.list_instances()
    except brev.BrevNotInstalled as exc:
        result.update(state="not_installed", detail=str(exc))
        return result
    except brev.BrevLoginRequired:
        result.update(state="logged_out", detail="The Brev CLI on the backend host is not logged in.")
        return result
    except brev.BrevError as exc:
        result.update(state="error", detail=str(exc))
        return result
    try:
        orgs = brev.orgs()
        result["orgs"] = orgs
        active = next((o for o in orgs if o.get("active")), None)
        result["org"] = active.get("name") if active else None
    except brev.BrevError:
        pass  # older CLIs
    result["instances"] = [{"ref": i.get("name"), "name": i.get("name"), "state": (i.get("status") or "unknown").upper(),
                            "public_ip": None, "private_ip": None, "location": None, "config": {"instance_name": i.get("name")}}
                           for i in insts]
    return result


def _brev_login(values: Dict[str, Any], remember: bool) -> None:
    token = brev.clean_token(values.get("token") or "")
    if not token:
        raise AccountError("Token is required")
    try:
        brev.login(token)
        if values.get("org"):
            brev.set_org(values["org"])
    except brev.BrevError as exc:
        raise AccountError(str(exc)) from exc
    if remember:
        _store("brev", {"token": token, "org": values.get("org") or None})


def _cloud_status(provider_id: str) -> Dict[str, Any]:
    values = _stored(provider_id)
    result: Dict[str, Any] = {"identity": None, "org": None, "orgs": [], "instances": [], "state": "logged_out", "detail": None}
    if not values:
        result["detail"] = "Not connected — add credentials to list and start VMs."
        return result
    adapter = cloud.ADAPTERS[provider_id]
    try:
        result["identity"] = adapter.identity(values)
        result["instances"] = adapter.instances(values)
        result["state"] = "logged_in"
    except cloud.CloudError as exc:
        result.update(state="error", detail=str(exc))
    return result


def status(provider_id: str) -> Dict[str, Any]:
    p = _require(provider_id)
    kind = p["account"]["kind"]
    st = _brev_status() if kind == "cli" else _cloud_status(provider_id)
    stored = _stored(provider_id)
    return {
        "provider": provider_id, "label": p["account"].get("label") or p["label"], "kind": kind,
        "identity": st["identity"], "org": st["org"], "orgs": st["orgs"], "instances": st["instances"],
        "settings": _settings(p, stored), "state": st["state"], "detail": st["detail"],
        "token_saved": bool(stored), "checked_at": datetime.now(timezone.utc).isoformat(),
    }


def login(provider_id: str, values: Dict[str, Any], remember: bool = False) -> Dict[str, Any]:
    p = _require(provider_id)
    if p["account"]["kind"] == "cli":
        _brev_login(values, remember)
    else:
        adapter = cloud.ADAPTERS[provider_id]
        try:
            adapter.creds(values)
            adapter.identity(values)
        except cloud.CloudError as exc:
            raise AccountError(str(exc)) from exc
        keys = {f["key"] for f in p["account"].get("fields", [])}
        _store(provider_id, {k: v for k, v in values.items() if k in keys and v not in (None, "")})
    st = status(provider_id)
    if st["state"] != "logged_in":
        raise AccountError(f"Logged in, but the account still reports: {st['detail'] or st['state']}")
    return st


def set_org(provider_id: str, org: str) -> Dict[str, Any]:
    p = _require(provider_id)
    if p["account"]["kind"] != "cli":
        raise AccountError(f"{p['label']} has no organizations")
    if not (org or "").strip():
        raise AccountError("Choose an organization")
    try:
        brev.set_org(org.strip())
    except brev.BrevError as exc:
        raise AccountError(str(exc)) from exc
    stored = _stored(provider_id)
    if stored:
        stored["org"] = org.strip()
        _store(provider_id, stored)
    return status(provider_id)


def logout(provider_id: str) -> Dict[str, Any]:
    p = _require(provider_id)
    if p["account"]["kind"] == "cli":
        try:
            brev.logout()
        except brev.BrevError:
            pass
    _store(provider_id, None)
    return status(provider_id)


def start_instance(provider_id: str, ref: str) -> Dict[str, Any]:
    p = _require(provider_id)
    if p["account"]["kind"] != "api":
        raise AccountError(f"Start {p['label']} instances from its own console")
    values = _stored(provider_id)
    if not values:
        raise AccountError(f"Connect the {p['label']} account first")
    try:
        cloud.ADAPTERS[provider_id].start(values, ref)
    except cloud.CloudError as exc:
        raise AccountError(str(exc)) from exc
    return status(provider_id)
