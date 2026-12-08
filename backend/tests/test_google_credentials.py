"""Credential text detection, verification statuses, fingerprints and per-workspace
contexts (``providers/google/credentials.py``, ``providers/context.py``).

The fixture key is generated at test time with ``cryptography``; no real key is
ever committed or printed."""
from __future__ import annotations

import json
import sys
import types as pytypes

import pytest

from app.providers import context as pctx
from app.providers.google import credentials as gcreds


@pytest.fixture(scope="module")
def key_text() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    pk = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = pk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    return json.dumps({
        "type": "service_account", "project_id": "ws-project", "private_key_id": "abc123", "private_key": pem,
        "client_email": "runtime@ws-project.iam.gserviceaccount.com", "client_id": "1",
        "token_uri": "https://oauth2.googleapis.com/token",
    })


def test_kind_detection(key_text):
    assert gcreds.kind_of(key_text) == "key"
    assert gcreds.kind_of("runtime@ws-project.iam.gserviceaccount.com") == "email"
    assert gcreds.kind_of("AIzaSyNotAKey") is None
    assert gcreds.kind_of("") is None


def test_project_of(key_text):
    assert gcreds.project_of(key_text) == "ws-project"
    assert gcreds.project_of("runtime@other-proj.iam.gserviceaccount.com") == "other-proj"


def test_malformed_input_is_rejected():
    with pytest.raises(ValueError) as exc:
        gcreds.from_text("{not json")
    assert str(exc.value) == gcreds.MSG_NOT_A_KEY
    check = gcreds.verify("just some text")
    assert (check.ok, check.status, check.message) == (False, "invalid", gcreds.MSG_NOT_A_KEY)


def test_fingerprint_is_stable_and_whitespace_insensitive(key_text):
    a = gcreds.fingerprint_of(key_text)
    b = gcreds.fingerprint_of("  " + key_text + "\n")
    assert a and a == b
    assert gcreds.fingerprint_of(key_text.replace("abc123", "zzz999")) != a
    assert len(a) >= 8 and "PRIVATE" not in a


def test_same_project(key_text):
    assert gcreds.same_project(key_text, "x@ws-project.iam.gserviceaccount.com") is True
    assert gcreds.same_project(key_text, "x@other.iam.gserviceaccount.com") is False
    assert gcreds.same_project(key_text, "garbage") is None


@pytest.mark.parametrize(
    "refresh_error, list_error, status",
    [
        (None, None, "valid"),
        (Exception("invalid_grant: Invalid JWT Signature."), None, "invalid"),
        (None, "403", "invalid"),
        (None, "429", "rate_limited"),
        (ConnectionError("network down"), None, "unreachable"),
    ],
)
def test_verify_statuses(monkeypatch, key_text, refresh_error, list_error, status):
    def fake_refresh(creds, timeout=10.0):
        if refresh_error is not None:
            raise refresh_error

    def fake_list(creds, project):
        if list_error:
            from google.genai import errors

            code = int(list_error)
            raise errors.ClientError(code, {"error": {"code": code, "message": "denied" if code == 403 else "slow down", "status": "X"}})
        return ["gemini-3.8-flash", "gemini-4-argon"]

    monkeypatch.setattr(gcreds, "_refresh", fake_refresh)
    monkeypatch.setattr(gcreds, "_list_gemini_models", fake_list)
    check = gcreds.verify(key_text)
    assert check.status == status
    assert check.ok is (status == "valid")
    if status == "valid":
        assert check.models == ["gemini-3.8-flash", "gemini-4-argon"]
        assert "ws-project" in check.message


@pytest.fixture
def fake_store(monkeypatch, key_text):
    """A stand-in for ``app.auth.store`` (built in a later phase)."""
    keys = {"ws-a": key_text, "ws-default": "platform"}
    mod = pytypes.ModuleType("app.auth.store")
    mod.workspace_key = lambda ws: keys.get(ws)
    monkeypatch.setitem(sys.modules, "app.auth.store", mod)
    import app.auth as auth_pkg

    monkeypatch.setattr(auth_pkg, "store", mod, raising=False)
    return keys


def test_context_for_workspace_is_cached_and_evicted(fake_store):
    a1 = pctx.context_for_workspace("ws-a")
    a2 = pctx.context_for_workspace("ws-a")
    assert a1 is a2
    assert a1.project == "ws-project"
    assert a1.bucket == "ws-project-mdat"
    assert a1.workspace_id == "ws-a"
    pctx.forget("ws-a")
    assert pctx.context_for_workspace("ws-a") is not a1


def test_platform_sentinel_uses_platform_credentials(fake_store):
    ctx = pctx.context_for_workspace("ws-default")
    assert ctx.project == "test-project"
    assert ctx.workspace_id == "ws-default"
    assert ctx.credentials is pctx.platform_context().credentials


def test_missing_key_raises_workspace_key_missing(fake_store):
    from app.dependencies import WorkspaceKeyMissing

    with pytest.raises(WorkspaceKeyMissing):
        pctx.context_for_workspace("ws-unknown")
