"""OAuth 2.0 authorization-code flow with PKCE for connectors whose MCP servers need
user consent.

UI asks for an auth URL -> the user consents at the provider -> the provider
redirects to ``/api/connectors/oauth/callback`` -> ``complete`` -> 302 back to the
connector page. The callback is unauthenticated by design (the browser arrives from
a third-party site); the one-time ``state`` (10 minutes) is the authorisation.
Tokens live in the vault under the credential's name.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from urllib.parse import urlencode, urlparse

import httpx

from app.config import settings
from app.providers.errors import InvalidRequest, ProviderError

logger = logging.getLogger(__name__)

STATE_TTL = timedelta(minutes=10)
EXPIRED = "This sign-in link has expired. Start again from the connector page."


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def redirect_uri() -> str:
    host = (settings.PUBLIC_HOST or "localhost:8000").strip().rstrip("/")
    if host.startswith(("http://", "https://")):
        return f"{host}/api/connectors/oauth/callback"
    scheme = "http" if host.startswith(("localhost", "127.0.0.1")) else "https"
    return f"{scheme}://{host}/api/connectors/oauth/callback"


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


# --------------------------------------------------------------------------- discovery
async def discover(server: str) -> Dict[str, Any]:
    """OAuth config from the MCP server's protected-resource metadata (RFC 9728 / 8414)."""
    parsed = urlparse(server)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        auth_server = origin
        try:
            r = await client.get(f"{origin}/.well-known/oauth-protected-resource")
            if r.status_code == 200:
                servers = r.json().get("authorization_servers") or []
                if servers:
                    auth_server = servers[0].rstrip("/")
        except Exception:
            pass
        meta: Dict[str, Any] = {}
        for path in ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
            try:
                r = await client.get(f"{auth_server}{path}")
                if r.status_code == 200:
                    meta = r.json()
                    break
            except Exception:
                continue
        if not meta:
            raise InvalidRequest(message="The connector's MCP server does not publish OAuth metadata; enter the OAuth settings by hand.")
        cfg = {
            "authorization_url": meta.get("authorization_endpoint"),
            "token_url": meta.get("token_endpoint"),
            "scopes": meta.get("scopes_supported") or [],
        }
        reg = meta.get("registration_endpoint")
        if reg:
            r = await client.post(reg, json={
                "client_name": "MDAT connector",
                "redirect_uris": [redirect_uri()],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            })
            if r.status_code in (200, 201):
                data = r.json()
                cfg["client_id"] = data.get("client_id")
                if data.get("client_secret"):
                    cfg["client_secret"] = data["client_secret"]
        return cfg


async def _oauth_config(ctx: Any, connector: Dict[str, Any]) -> Dict[str, Any]:
    cfg = dict(connector.get("oauth") or {})
    if cfg.get("authorization_url") and cfg.get("token_url") and cfg.get("client_id"):
        return cfg
    found = await discover(connector["server"])
    found.update({k: v for k, v in cfg.items() if v})
    from app.providers.google import connectors

    await asyncio.to_thread(connectors.update_connector, ctx, connector["id"], {"oauth": found})
    raw = await asyncio.to_thread(connectors._raw, ctx, connector["id"])
    return dict(raw.get("oauth") or {})


def _client_secret(cfg: Dict[str, Any]) -> Optional[str]:
    ref = cfg.get("client_secret_ref")
    if not ref:
        return cfg.get("client_secret")
    from app.providers.google import connectors

    data = connectors._vault_get(ref) or {}
    return data.get("client_secret")


# --------------------------------------------------------------------------- flow
async def start(ctx: Any, connector: Dict[str, Any], scope: str, owner_id: str, credentials_name: str = "default", redirect_after: Optional[str] = None) -> Dict[str, Any]:
    from app.providers.models import ProviderOAuthState

    cfg = await _oauth_config(ctx, connector)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)[:96]

    def _save() -> None:
        db = _session()
        try:
            db.add(ProviderOAuthState(
                state=state, workspace_id=getattr(ctx, "workspace_id", None), connector_id=connector["id"], scope=scope,
                owner_id=owner_id, credentials_name=credentials_name or "default", code_verifier=verifier,
                redirect_after=redirect_after, expires_at=datetime.now(timezone.utc) + STATE_TTL,
            ))
            db.commit()
        finally:
            db.close()

    await asyncio.to_thread(_save)
    params = {
        "response_type": "code",
        "client_id": cfg["client_id"],
        "redirect_uri": redirect_uri(),
        "state": state,
        "code_challenge": pkce_challenge(verifier),
        "code_challenge_method": "S256",
    }
    scopes = cfg.get("scopes") or []
    if scopes:
        params["scope"] = " ".join(scopes) if isinstance(scopes, list) else str(scopes)
    sep = "&" if "?" in cfg["authorization_url"] else "?"
    return {"auth_url": f"{cfg['authorization_url']}{sep}{urlencode(params)}", "ttl": int(STATE_TTL.total_seconds())}


def _pop_state(state: str) -> Dict[str, Any]:
    from app.auth.context import unscoped
    from app.providers.models import ProviderOAuthState

    with unscoped():
        db = _session()
        try:
            row = db.query(ProviderOAuthState).filter_by(state=state).first()
            if row is None:
                raise InvalidRequest(message=EXPIRED)
            data = {c: getattr(row, c) for c in ("connector_id", "scope", "owner_id", "credentials_name", "code_verifier", "redirect_after", "expires_at", "workspace_id")}
            db.delete(row)
            db.commit()
        finally:
            db.close()
    expires = data["expires_at"]
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        raise InvalidRequest(message=EXPIRED)
    return data


async def _token_request(cfg: Dict[str, Any], form: Dict[str, str]) -> Dict[str, Any]:
    secret = await asyncio.to_thread(_client_secret, cfg)
    form = dict(form, client_id=cfg["client_id"])
    if secret:
        form["client_secret"] = secret
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.post(cfg["token_url"], data=form, headers={"Accept": "application/json"})
    try:
        data = r.json()
    except ValueError:
        data = dict(item.split("=", 1) for item in r.text.split("&") if "=" in item)
    if r.status_code >= 400 or "access_token" not in data:
        raise ProviderError(502, "oauth_failed", data.get("error_description") or data.get("error") or "The sign-in provider refused the request.")
    return data


def _tokens(data: Dict[str, Any], previous: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    expires_in = int(data.get("expires_in") or 3600)
    return {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token") or (previous or {}).get("refresh_token"),
        "token_type": data.get("token_type", "Bearer"),
        "expires_at": time.time() + expires_in,
    }


async def complete(state: str, code: str) -> Dict[str, Any]:
    """Validate and consume the state, exchange the code, store tokens. Returns redirect info."""
    from app.auth.context import use_workspace
    from app.providers import context as pctx
    from app.providers.google import connectors

    st = await asyncio.to_thread(_pop_state, state)
    with use_workspace(st["workspace_id"]):
        ctx = pctx.current_context()
        raw = await asyncio.to_thread(connectors._raw, ctx, st["connector_id"])
        cfg = dict(raw.get("oauth") or {})
        data = await _token_request(cfg, {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(), "code_verifier": st["code_verifier"]})
        tokens = _tokens(data)
        ref = connectors.vault_name(raw["id"], st["scope"], st["owner_id"], st["credentials_name"])

        def _store() -> None:
            from app.providers.models import ProviderConnectorCredential

            connectors._vault_put(ref, tokens, raw["name"])
            db = _session()
            try:
                cred = db.query(ProviderConnectorCredential).filter_by(connector_id=raw["id"], scope=st["scope"], owner_id=st["owner_id"], name=st["credentials_name"]).first()
                if cred is None:
                    db.add(ProviderConnectorCredential(workspace_id=st["workspace_id"], connector_id=raw["id"], scope=st["scope"], owner_id=st["owner_id"], name=st["credentials_name"], vault_ref=ref, is_default=True))
                db.commit()
            finally:
                db.close()

        await asyncio.to_thread(_store)
    return {"connector_id": raw["id"], "redirect_after": st["redirect_after"] or f"/connectors/{raw['id']}"}


async def token_for(ctx: Any, connector: Dict[str, Any], scope: str, owner_id: str, name: str) -> Optional[str]:
    """A valid access token; refreshed when fewer than 60 s remain."""
    from app.providers.google import connectors

    ref = connectors.vault_name(connector["id"], scope, owner_id, name)
    tokens = await asyncio.to_thread(connectors._vault_get, ref)
    if not tokens or not tokens.get("access_token"):
        return None
    if float(tokens.get("expires_at") or 0) - time.time() > 60:
        return tokens["access_token"]
    if not tokens.get("refresh_token"):
        return tokens["access_token"]
    cfg = dict(connector.get("oauth") or {})
    try:
        data = await _token_request(cfg, {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]})
    except ProviderError as exc:
        logger.info("token refresh for %s failed: %s", connector.get("name"), exc.message)
        return tokens["access_token"]
    fresh = _tokens(data, tokens)
    await asyncio.to_thread(connectors._vault_put, ref, fresh, connector.get("name") or "connector")
    return fresh["access_token"]
