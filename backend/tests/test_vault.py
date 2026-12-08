"""The vault (app.vault): values are encrypted and bound to their entry, never listed, resolved only for code allowed
to use them, scrubbed from results, and every change is audited."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.config import settings
from app.vault import crypto, redact, store
from app.vault.models import VaultSecret

SECRET = "sk-live-0123456789abcdef"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def vault(monkeypatch):
    """A temporary vault database with a test key (never the key file)."""
    __import__("app.vault.models")
    path = os.path.join(tempfile.mkdtemp(prefix="vault_"), "v.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=engine))
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("VAULT_MASTER_KEYS", key)
    monkeypatch.delenv("VAULT_ADMIN_TOKEN", raising=False)
    for name, value in (("VAULT_ENABLED", True), ("VAULT_ALLOW_REVEAL", False), ("VAULT_AUDIT_USE", True),
                        ("VAULT_VERSION_HISTORY", 5), ("VAULT_DEFAULT_EXPIRY_DAYS", 0), ("VAULT_ENV_FALLBACK", True)):
        monkeypatch.setattr(settings, name, value, raising=False)
    crypto.reset()
    yield key
    crypto.reset()
    engine.dispose()


def _audit(action=None):
    return [(e["action"], e["outcome"], e["consumer"]) for e in reversed(store.audit_log(action=action))]


# --------------------------------------------------------------------------- storage
def test_a_value_is_encrypted_and_never_listed(vault):
    entry = store.create_secret("OPENWEATHER_API_KEY", SECRET, service="OpenWeather")
    assert entry["hint"] == "••••cdef" and entry["has_value"] and entry["sensitive"]
    assert entry["label"] == "Openweather Api Key"
    with database.SessionLocal() as s:
        row = s.query(VaultSecret).one()
        assert SECRET not in row.ciphertext and row.key_id == crypto.primary_key_id()
    for listed in (store.list_secrets(), [store.get_secret("OPENWEATHER_API_KEY")], store.catalogue()):
        assert SECRET not in json.dumps(listed, default=str)
    with pytest.raises(store.VaultError, match="already exists"):
        store.create_secret("OPENWEATHER_API_KEY", "other-value")
    assert _audit() == [("create", "ok", None)]


def test_names_are_normalised_and_validated(vault):
    assert store.normalise_name("open-weather api key") == "OPEN_WEATHER_API_KEY"
    assert store.normalise_name("2fa token") == "S_2FA_TOKEN"
    for bad in ("lower_case", "X", "1ABC", "HAS SPACE"):
        with pytest.raises(store.VaultError, match="capital letters"):
            store.create_secret(bad, "value-123")
    with pytest.raises(store.VaultError, match="full URL"):
        store.create_secret("SERVICE_URL", "example.com", kind="url")
    with pytest.raises(store.VaultError, match="single line"):
        store.create_secret("SERVICE_TOKEN", "abc\ndef", kind="token")
    with pytest.raises(store.VaultError, match="Unknown kind"):
        store.create_secret("SERVICE_X", "abcdef", kind="weird")
    url = store.create_secret("SERVICE_URL", "https://api.example.com", kind="url")
    assert url["sensitive"] is False and url["hint"] == "https://api.example.com"


def test_the_ciphertext_is_bound_to_its_entry(vault):
    a = store.create_secret("FIRST_KEY", SECRET)
    b = store.create_secret("SECOND_KEY", "another-secret-value")
    with database.SessionLocal() as s:
        first = s.get(VaultSecret, a["id"])
        second = s.get(VaultSecret, b["id"])
        second.ciphertext = first.ciphertext  # copied between rows
        s.commit()
    res = store.resolve(["SECOND_KEY"])
    assert res.values == {} and res.problems == {"SECOND_KEY": "error"}
    with pytest.raises(crypto.VaultCryptoError, match="different entry"):
        crypto.decrypt(crypto.encrypt("v", a["id"]), b["id"])
    with pytest.raises(crypto.VaultCryptoError, match="could not be decrypted"):
        crypto.decrypt("not-a-token", a["id"])


# --------------------------------------------------------------------------- resolution
def test_resolve_checks_the_status_and_the_consumer(vault):
    store.create_secret("WEATHER_KEY", SECRET, allowed_consumers=["weather_*", "forecast"])
    store.create_secret("OLD_KEY", "expired-value-1", expires_at="2001-01-01T00:00:00")
    store.create_secret("OFF_KEY", "disabled-value", )
    store.update_secret("OFF_KEY", disabled=True)

    ok = store.resolve(["WEATHER_KEY"], consumer="weather_lookup@3")
    assert ok.values == {"WEATHER_KEY": SECRET}
    assert store.resolve(["WEATHER_KEY"], consumer="forecast").values == {"WEATHER_KEY": SECRET}
    denied = store.resolve(["WEATHER_KEY"], consumer="exfiltrate")
    assert denied.values == {} and denied.problems == {"WEATHER_KEY": "denied"}
    other = store.resolve(["OLD_KEY", "OFF_KEY", "NOPE_KEY"])
    assert other.problems == {"OLD_KEY": "expired", "OFF_KEY": "disabled", "NOPE_KEY": "missing"}

    entry = store.get_secret("WEATHER_KEY")
    assert entry["use_count"] == 2 and entry["last_used_by"] == "forecast"
    assert ("denied", "denied", "exfiltrate") in _audit()
    assert [a for a in _audit("use")] == [("use", "ok", "weather_lookup@3"), ("use", "ok", "forecast")]


def test_a_status_check_does_not_count_as_a_use(vault):
    store.create_secret("WEATHER_KEY", SECRET, allowed_consumers=["weather_*"])
    st = store.status(["WEATHER_KEY", "NOPE_KEY"], consumer="weather_lookup")
    assert st["WEATHER_KEY"]["usable"] and st["WEATHER_KEY"]["reason"] == "ok"
    assert st["NOPE_KEY"] == {**st["NOPE_KEY"], "exists": False, "reason": "missing"}
    assert store.status(["WEATHER_KEY"], consumer="other")["WEATHER_KEY"]["reason"] == "denied"
    assert SECRET not in json.dumps(st)
    assert store.get_secret("WEATHER_KEY")["use_count"] == 0
    assert _audit("use") == []


def test_with_the_vault_off_nothing_resolves(vault, monkeypatch):
    store.create_secret("WEATHER_KEY", SECRET)
    monkeypatch.setattr(settings, "VAULT_ENABLED", False)
    assert store.resolve(["WEATHER_KEY"]).problems == {"WEATHER_KEY": "missing"}
    assert store.status(["WEATHER_KEY"])["WEATHER_KEY"]["reason"] == "vault_off"
    with pytest.raises(store.VaultError, match="switched off"):
        store.create_secret("NEW_KEY", "value-123")


# --------------------------------------------------------------------------- history and reveal
def test_versions_rollback_and_the_history_limit(vault, monkeypatch):
    monkeypatch.setattr(settings, "VAULT_VERSION_HISTORY", 2)
    store.create_secret("ROTATED_KEY", "value-number-1")
    for n in range(2, 5):
        store.set_value("ROTATED_KEY", f"value-number-{n}")
    listed = store.versions("ROTATED_KEY")
    assert [v["version"] for v in listed] == [4, 3, 2]  # current + the two kept
    with pytest.raises(store.VaultError, match="not kept any more"):
        store.rollback("ROTATED_KEY", 1)
    restored = store.rollback("ROTATED_KEY", 3)
    assert restored["version"] == 5
    assert store.resolve(["ROTATED_KEY"]).values == {"ROTATED_KEY": "value-number-3"}
    assert "restored version 3 as 5" in store.audit_log(action="rollback")[0]["detail"]


def test_reveal_is_gated_and_audited(vault, monkeypatch):
    store.create_secret("REVEAL_KEY", SECRET)
    with pytest.raises(PermissionError, match="switched off"):
        store.reveal("REVEAL_KEY")
    monkeypatch.setattr(settings, "VAULT_ALLOW_REVEAL", True)
    assert store.reveal("REVEAL_KEY") == SECRET
    assert [(a, o) for a, o, _ in _audit("reveal")] == [("reveal", "denied"), ("reveal", "ok")]
    # A non-sensitive value can always be read back.
    monkeypatch.setattr(settings, "VAULT_ALLOW_REVEAL", False)
    store.create_secret("SERVICE_USER", "svc-user", kind="username")
    assert store.reveal("SERVICE_USER") == "svc-user"


def test_making_an_entry_sensitive_hides_its_hint(vault):
    entry = store.create_secret("ACCOUNT_ID", "account-12345678", kind="config")
    assert entry["hint"] == "account-12345678"
    assert store.update_secret("ACCOUNT_ID", sensitive=True)["hint"] == "••••5678"
    assert store.update_secret("ACCOUNT_ID", sensitive=False)["hint"] == "account-12345678"


# --------------------------------------------------------------------------- keys and matching
def test_master_key_rotation(vault, monkeypatch):
    store.create_secret("ROTATE_KEY", SECRET)
    store.set_value("ROTATE_KEY", SECRET + "-2")
    old_id = crypto.primary_key_id()
    new_key = crypto.generate_key()
    monkeypatch.setenv("VAULT_MASTER_KEYS", f"{new_key},{vault}")
    crypto.reset()
    assert store.list_secrets()[0]["old_key"] is True
    out = store.rotate_master_key()
    assert out == {"rotated": 1, "failed": [], "primary_key_id": crypto.key_id(new_key.encode())}
    assert out["primary_key_id"] != old_id
    monkeypatch.setenv("VAULT_MASTER_KEYS", new_key)  # the old key removed
    crypto.reset()
    assert store.resolve(["ROTATE_KEY"]).values == {"ROTATE_KEY": SECRET + "-2"}
    assert store.rollback("ROTATE_KEY", 1)["version"] == 3  # old versions were re-encrypted too


def test_candidates_rank_exact_matches_first_then_by_service(vault):
    store.create_secret("OPENWEATHER_API_KEY", SECRET, service="OpenWeather")
    store.create_secret("OWM_TOKEN", "token-value-1", kind="token", service="openweather")
    store.create_secret("WEATHER_BACKUP_KEY", "backup-value-1")
    store.create_secret("STRIPE_KEY", "stripe-value-1", service="Stripe")
    found = store.candidates("OPENWEATHER_API_KEY", service="OpenWeather", kind="api_key")
    assert [c["name"] for c in found][:2] == ["OPENWEATHER_API_KEY", "OWM_TOKEN"]
    assert found[0]["score"] == 1.0 and found[1]["score"] == 0.6
    assert "STRIPE_KEY" not in [c["name"] for c in found]
    assert [c["name"] for c in store.candidates("WEATHER_BACKUP")] == ["WEATHER_BACKUP_KEY"]


# --------------------------------------------------------------------------- scrubbing
def test_redact_masks_values_anywhere():
    values = {"API_KEY": SECRET, "SHORT": "eu", "LONGER": SECRET + "-extended"}
    result = {"url": f"https://x/?appid={SECRET}", "nested": [("t", SECRET + "-extended")],
              SECRET: "as a key", "region": "eu", "n": 1}
    out = redact.scrub(result, values)
    assert out["url"] == "https://x/?appid=[vault:API_KEY]"
    assert out["nested"] == [("t", "[vault:LONGER]")]  # the longest value is replaced whole
    assert out["[vault:API_KEY]"] == "as a key"
    assert out["region"] == "eu" and out["n"] == 1  # short values are no secret
    assert redact.scrub(result, {}) is result


# --------------------------------------------------------------------------- routes
@pytest.fixture
def client(vault):
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)  # no lifespan: the routes read only the temporary database


def test_the_routes_never_return_values(client):
    resp = client.post("/api/vault/secrets", json={"name": "ROUTE_KEY", "value": SECRET, "service": "Svc"})
    assert resp.status_code == 201, resp.text
    entry_id = resp.json()["id"]
    for path in ("/api/vault", "/api/vault/secrets/ROUTE_KEY", f"/api/vault/secrets/{entry_id}/versions",
                 "/api/vault/status?names=ROUTE_KEY", "/api/vault/candidates?name=ROUTE_KEY", "/api/vault/audit"):
        r = client.get(path)
        assert r.status_code == 200, (path, r.text)
        assert SECRET not in r.text, path
    assert client.post("/api/vault/secrets/ROUTE_KEY/reveal").status_code == 403
    assert client.post("/api/vault/secrets", json={"name": "bad name", "value": "x"}).status_code == 422
    assert client.get("/api/vault/secrets/NOPE_KEY").status_code == 404


def test_the_admin_token_guards_writes(client, monkeypatch):
    monkeypatch.setenv("VAULT_ADMIN_TOKEN", "unlock-me")
    body = {"name": "GUARDED_KEY", "value": SECRET}
    assert client.post("/api/vault/secrets", json=body).status_code == 401
    assert client.post("/api/vault/secrets", json=body, headers={"X-Vault-Token": "wrong"}).status_code == 401
    assert client.post("/api/vault/secrets", json=body, headers={"X-Vault-Token": "unlock-me"}).status_code == 201
    assert client.delete("/api/vault/secrets/GUARDED_KEY").status_code == 401
    assert client.get("/api/vault/secrets/GUARDED_KEY").status_code == 200  # reading stays open
    assert client.get("/api/vault").json()["admin_token_required"] is True


# --------------------------------------------------------------------------- the tool resolver
class _Resp:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


def test_execute_learns_secret_names_and_masks_the_result(vault, monkeypatch):
    from app.services.tool_resolver import tool_resolver

    store.create_secret("WEATHER_KEY", SECRET, allowed_consumers=["weather_lookup"])
    sent = []

    async def send(method, url, **kw):
        sent.append(json.loads(json.dumps(kw["json"])))
        if "secrets" not in kw["json"]:
            return _Resp(428, {"detail": {"secrets": ["WEATHER_KEY"]}})
        return _Resp(200, {"result": {"status": "error", "message": f"401 for ?appid={SECRET}"},
                           "tool_name": "weather_lookup", "version": 2})

    monkeypatch.setattr(tool_resolver, "_send", send)
    monkeypatch.setattr(tool_resolver, "_secret_names", {})
    out = run(tool_resolver.execute_tool("weather_lookup", {"city": "Leeds"}, version=2))
    assert len(sent) == 2 and sent[0]["vault"] is True and "secrets" not in sent[0]
    assert sent[1]["secrets"] == {"WEATHER_KEY": SECRET} and sent[1]["secret_names"] == ["WEATHER_KEY"]
    assert out["result"]["message"] == "401 for ?appid=[vault:WEATHER_KEY]"
    # The names are remembered: the next call sends the secret at once.
    sent.clear()
    run(tool_resolver.execute_tool("weather_lookup", {"city": "York"}))
    assert len(sent) == 1 and sent[0]["secrets"] == {"WEATHER_KEY": SECRET}


# --------------------------------------------------------------------------- deployment packaging
def test_packaging_fills_blank_tool_secrets_only_when_asked(vault):
    from app.services import workflow_packager as wp
    from app.services.workflow_engine.models import DeploymentManifest, DeploymentSetup, DeploymentSetupField

    store.create_secret("WEATHER_KEY", SECRET)
    store.create_secret("GIVEN_KEY", "vault-version-of-given")
    manifest = DeploymentManifest(workflow_name="forecast", setup=[
        DeploymentSetupField(key="WEATHER_KEY", secret=True, group="tool", in_vault=True),
        DeploymentSetupField(key="GIVEN_KEY", secret=True, group="tool", in_vault=True),
        DeploymentSetupField(key="CONNECTOR_TOKEN", secret=True, group="connector", in_vault=True),
    ])
    given = {"GIVEN_KEY": "typed-by-the-user"}
    filled = wp._render_env(manifest, DeploymentSetup(env=given, use_vault=True), None, {}, template=False)
    assert f"WEATHER_KEY={SECRET}" in filled
    assert "GIVEN_KEY=typed-by-the-user" in filled
    assert "CONNECTOR_TOKEN=" in filled and "CONNECTOR_TOKEN=sk" not in filled
    plain = wp._render_env(manifest, DeploymentSetup(env=given, use_vault=False), None, {}, template=False)
    assert SECRET not in plain
    template = wp._render_env(manifest, DeploymentSetup(env=given, use_vault=True), None, {}, template=True)
    assert SECRET not in template and "typed-by-the-user" not in template
