"""Accounts, sessions, workspaces, roles and RBAC (``app.auth``), from the store up through the HTTP middleware.
No Google Cloud calls: the workspace credential check (``workspace_credentials.verify``) is stubbed, and the
service-account keys are fake JSON with a throwaway private-key placeholder."""
from __future__ import annotations

import json
import os
import re
import tempfile

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.auth import config as acfg
from app.auth import passwords, permissions, scoping, store
from app.auth import workspace_credentials as wc
from app.auth.context import Principal, use_principal, use_workspace
from app.auth.store import AuthError
from app.vault import crypto

USER_PW = "correct horse battery"
ADMIN_PW = "staple-orbit-lantern-42"
NEW_PW = "violet quarry sundial 7"
BAD_KEY = "does-not-verify"


def _key(project="proj-a", email="robot@proj-a.iam.gserviceaccount.com", key_id="k1"):
    """A fake service-account key: the right shape, a placeholder private key, never valid with Google."""
    return json.dumps({"type": "service_account", "project_id": project, "private_key_id": key_id,
                       "private_key": "-----BEGIN PRIVATE KEY-----\nTHROWAWAY\n-----END PRIVATE KEY-----\n",
                       "client_email": email})


def _err(fn, *args, **kwargs):
    with pytest.raises(AuthError) as exc:
        fn(*args, **kwargs)
    return exc.value


@pytest.fixture
def auth_db(monkeypatch):
    """A fresh auth database with the built-in roles and the Default workspace; key checks accept."""
    from app.auth import models
    from app.providers.google import credentials as gcreds

    path = os.path.join(tempfile.mkdtemp(prefix="auth_"), "a.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine, tables=[m.__table__ for m in (
        models.Admin, models.AuditEvent, models.AuthSession, models.AuthToken, models.Membership, models.Role,
        models.User, models.Workspace)])
    # the platform's own identity, without asking the GCE metadata server
    monkeypatch.setattr(gcreds, "platform_email", lambda: "platform@test-project.iam.gserviceaccount.com")
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setenv("VAULT_MASTER_KEYS", Fernet.generate_key().decode("ascii"))
    for name in ("ADMIN_EMAIL", "ADMIN_INITIAL_PASSWORD", "AUTH_IP_ATTEMPTS", "AUTH_MAX_FAILED_LOGINS"):
        monkeypatch.delenv(name, raising=False)
    crypto.reset()
    from argon2 import PasswordHasher

    monkeypatch.setattr(passwords, "_hasher", PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1))  # speed

    def verify(text):
        if BAD_KEY in str(text):
            return wc.KeyCheck(False, "invalid", "The key was refused by Google Cloud.")
        return wc.KeyCheck(True, "valid", "The key works.", ["gemini-3.8-flash"])

    monkeypatch.setattr(wc, "verify", verify)
    monkeypatch.setattr(scoping, "_default_workspace_id", None)
    store._clear_principals()
    store._key_cache.clear()
    store._ip_attempts.clear()
    store.ensure_system_roles()
    default = store.ensure_default_workspace()
    yield {"default": default, "roles": {r["system_key"]: r["id"] for r in store.list_roles() if r["system"]}}
    store._clear_principals()
    store._key_cache.clear()
    store._ip_attempts.clear()
    crypto.reset()
    engine.dispose()


def _user(auth_db, email, role="builder", workspaces=None, password=USER_PW):
    """An active user (invited, then the invite accepted)."""
    wss = workspaces or [auth_db["default"]]
    created = store.create_user(email, "Pat Example", [{"workspace_id": w, "role_id": auth_db["roles"][role]}
                                                       for w in wss])
    store.accept_link(created["link"].rsplit("/", 1)[1], password)
    return created["id"]


def _principal(kind, token):
    store._clear_principals()
    return store.resolve_session(kind, token)


# --------------------------------------------------------------------------- the policy table
def _api_routes():
    from fastapi.routing import APIRoute

    from app.main import app

    for r in app.routes:
        if isinstance(r, APIRoute) and r.path.startswith("/api/"):
            path = re.sub(r"\{[^}]+\}", "x", r.path[len("/api"):])
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                yield m, path


def test_every_api_route_has_an_access_rule():
    missing = [(m, p) for m, p in _api_routes() if permissions.match(m, p) is None]
    assert missing == []
    assert permissions.match("GET", "/no-such-endpoint") is None  # deny by default


def test_rules_name_only_known_permissions():
    for rule in permissions.RULES:
        assert all(p in permissions.BY_KEY for p in rule.perms), rule.pattern
        assert (rule.access == permissions.PERM) == bool(rule.perms), rule.pattern
        re.compile(rule.pattern)  # the browser evaluates the same patterns


@pytest.mark.parametrize("method,path,access,perms", [
    ("GET", "/workflows/executions/abc", "perm", ("workflows.view",)),
    ("POST", "/workflows/executions/abc/cancel", "perm", ("workflows.run",)),
    ("POST", "/workflows/claims/execute", "perm", ("workflows.run",)),
    ("POST", "/workflows/claims/publish", "perm", ("workflows.deploy",)),
    ("DELETE", "/workflows/claims", "perm", ("workflows.manage",)),
    ("POST", "/ontology/annotations", "perm", ("agents.manage", "tools.manage", "workflows.manage", "catalog.manage")),
    ("POST", "/ontology/concepts", "perm", ("catalog.manage",)),
    ("POST", "/chat/completions", "perm", ("chat.use", "orchestrator.use")),
    ("GET", "/settings", "perm", ("settings.view",)),
    ("GET", "/settings/public", "public", ()),
    ("POST", "/admin/auth/login", "public", ()),
    ("GET", "/auth/session", "self", ()),
    ("GET", "/status", "any", ()),
    ("GET", "/runs/r1", "user", ()),
    ("POST", "/databases/test", "perm", ("vault.manage", "workflows.manage", "tools.manage")),
    ("POST", "/vault/secrets/X/reveal", "perm", ("vault.reveal",)),
])
def test_policy_examples(method, path, access, perms):
    rule = permissions.match(method, path)
    assert rule is not None and rule.access == access and rule.perms == perms


@pytest.mark.parametrize("method,path", [
    ("PUT", "/settings"), ("POST", "/settings/reset"), ("GET", "/admin/users"), ("POST", "/admin/workspaces"),
    ("POST", "/vault/rotate-key"), ("POST", "/vault/generate-key"), ("DELETE", "/admin/roles/r1"),
])
def test_platform_administration_is_admin_only(method, path):
    assert permissions.match(method, path).access == permissions.ADMIN


def test_system_roles_are_ordered_by_power():
    sets = [set(r.permissions) for r in permissions.SYSTEM_ROLES]
    assert [r.key for r in permissions.SYSTEM_ROLES] == ["maintainer", "builder", "operator", "reviewer", "viewer"]
    assert sets[0] == set(permissions.PERMISSION_KEYS)
    assert sets[0] > sets[1] > sets[2] > sets[4] and sets[3] > sets[4]
    assert "workflows.deploy" not in sets[1] and "reviews.decide" not in sets[2]
    assert permissions.clean_permissions(["chat.use", "bogus", "chat.use"]) == ["chat.use"]


# --------------------------------------------------------------------------- passwords
def test_password_hashing_and_policy():
    h = passwords.hash_password(USER_PW)
    assert h.startswith("$argon2id$") and passwords.verify_password(h, USER_PW)
    assert not passwords.verify_password(h, "wrong password!") and not passwords.verify_password(None, USER_PW)
    assert not passwords.verify_password("not-a-hash", USER_PW)
    passwords.check_policy(USER_PW, email="pat@example.com", name="Pat Example")
    for pw, kw, msg in [("short1", {}, "at least 10"), ("x" * 129, {}, "at most 128"),
                        ("password123", {}, "too common"), ("aaaaaaaaaaaa", {}, "too simple"),
                        ("patrick-is-great-9", {"email": "patrick@example.com"}, "email address"),
                        ("hello-quixote-77", {"name": "Don Quixote"}, "your name"),
                        ("elevenchars", {"admin": True}, "at least 12")]:
        with pytest.raises(passwords.PasswordPolicyError, match=msg):
            passwords.check_policy(pw, **kw)
    passwords.check_policy("platform-admin-42x", name="Platform admin", admin=True)  # generic name words are fine
    assert passwords.token_hash("t") == passwords.token_hash("t") and passwords.same("a", "a")


# --------------------------------------------------------------------------- workspaces
def test_a_workspace_needs_a_working_unique_key(auth_db):
    assert _err(store.create_workspace, "Claims").code == "key_missing"
    assert _err(store.create_workspace, "Claims", _key(key_id=BAD_KEY)).status == 422
    ws = store.create_workspace("Claims", _key())
    assert ws["key_source"] == "stored" and ws["key_status"] == "valid" and ws["key_hint"].startswith("robot@…")
    assert "THROWAWAY" not in json.dumps(ws)
    assert _err(store.create_workspace, "claims", _key(key_id="k9")).code == "duplicate"  # names are unique
    assert _err(store.create_workspace, "Other", _key()).code == "duplicate_key"
    assert store.workspace_key(ws["id"]) == wc.normalise(_key())  # decrypted on demand
    check = store.check_key(_key(key_id="k2"))
    assert check["ok"] and check["models"] == ["gemini-3.8-flash"]


def test_the_default_workspace_uses_the_platform_key_and_is_protected(auth_db):
    default = auth_db["default"]
    assert store.workspace_key(default) == store.PLATFORM
    assert store.ensure_default_workspace() == default  # idempotent
    assert [w["name"] for w in store.list_workspaces()] == ["Default"]
    assert _err(store.update_workspace, default, disabled=True).code == "default"
    assert _err(store.delete_workspace, default).code == "default"
    assert _err(store.rotate_key, default, _key()).code == "default"


def test_rotating_to_another_projects_key_needs_confirmation(auth_db):
    ws = store.create_workspace("Claims", _key())["id"]
    other = _key(project="proj-b", email="robot@proj-b.iam.gserviceaccount.com", key_id="k7")
    assert _err(store.rotate_key, ws, other).code == "other_workspace"
    same = store.rotate_key(ws, _key(key_id="k2"))
    assert same["same_project"] is True and same["key_version"] == 2
    moved = store.rotate_key(ws, other, allow_other_workspace=True)
    assert moved["same_project"] is False and moved["key_version"] == 3
    assert store.workspace_key(ws) == wc.normalise(other)


def test_a_disabled_workspace_has_no_key_and_one_with_members_is_kept(auth_db):
    ws = store.create_workspace("Claims", _key())["id"]
    _user(auth_db, "pat@example.com", workspaces=[ws])
    store.update_workspace(ws, disabled=True)
    assert store.workspace_key(ws) is None
    assert _err(store.delete_workspace, ws).code == "memberships"
    empty = store.create_workspace("Empty", _key(key_id="k5"))["id"]
    assert store.delete_workspace(empty) == {"deleted": True}


# --------------------------------------------------------------------------- users and sessions
def test_a_user_needs_a_workspace(auth_db):
    created = store.create_user("lone@example.com", "Lone")
    assert _err(store.accept_link, created["link"].rsplit("/", 1)[1], USER_PW).code == "no_workspace"
    assert _err(store.login, "user", "lone@example.com", USER_PW).code == "no_workspace"
    assert _err(store.create_user, "not-an-email").code == "email"


def test_invite_login_logout(auth_db):
    created = store.create_user("pat@example.com", "Pat", [{"workspace_id": auth_db["default"],
                                                           "role_id": auth_db["roles"]["builder"]}])
    assert created["status"] == "invited" and created["link"].startswith("/invite/")
    token = created["link"].rsplit("/", 1)[1]
    assert store.link_info(token)["email"] == "pat@example.com"
    assert _err(store.login, "user", "pat@example.com", USER_PW).code == "credentials"  # no password yet
    first = store.accept_link(token, USER_PW)
    assert _err(store.accept_link, token, USER_PW).code == "link_invalid"  # one use
    p = _principal("user", first["token"])
    assert p.workspace_id == auth_db["default"] and p.role_name == "Builder" and p.can("tools.manage")
    session = store.login("user", "PAT@example.com ", USER_PW, ip="10.0.0.9")["token"]
    assert _principal("user", session).email == "pat@example.com"
    store.logout("user", session)
    assert _principal("user", session) is None and _principal("user", first["token"]) is not None


def test_a_wrong_password_locks_and_unknown_emails_look_the_same(auth_db, monkeypatch):
    uid = _user(auth_db, "pat@example.com")
    unknown = _err(store.login, "user", "nobody@example.com", USER_PW)
    wrong = _err(store.login, "user", "pat@example.com", "not the password")
    assert (unknown.status, unknown.message) == (wrong.status, wrong.message) == (401, store.GENERIC_LOGIN_ERROR)
    for _ in range(acfg.max_failed_logins() - 1):
        _err(store.login, "user", "pat@example.com", "not the password")
    locked = _err(store.login, "user", "pat@example.com", USER_PW)
    assert locked.status == 423 and "locked" in locked.message
    store.unlock_user(uid)
    assert store.login("user", "pat@example.com", USER_PW)["token"]


def test_the_per_ip_limit_counts_only_failures(auth_db, monkeypatch):
    monkeypatch.setenv("AUTH_IP_ATTEMPTS", "5")
    monkeypatch.setenv("AUTH_MAX_FAILED_LOGINS", "50")
    _user(auth_db, "pat@example.com")
    for _ in range(12):  # an office behind one address signs in all day
        store.login("user", "pat@example.com", USER_PW, ip="192.0.2.1")
    for _ in range(5):
        _err(store.login, "user", "pat@example.com", "wrong guess", ip="192.0.2.7")
    limited = _err(store.login, "user", "pat@example.com", USER_PW, ip="192.0.2.7")
    assert limited.status == 429 and limited.code == "rate_limited"
    assert store.login("user", "pat@example.com", USER_PW, ip="192.0.2.1")["token"]


def test_multiple_workspaces_switching_and_disabling(auth_db):
    claims = store.create_workspace("Claims", _key())["id"]
    _user(auth_db, "pat@example.com", role="viewer", workspaces=[auth_db["default"]])
    uid = store.list_users(q="pat")[0]["id"]
    store.set_memberships(uid, [{"workspace_id": auth_db["default"], "role_id": auth_db["roles"]["viewer"]},
                                {"workspace_id": claims, "role_id": auth_db["roles"]["builder"]}])
    token = store.login("user", "pat@example.com", USER_PW, workspace_id=claims)["token"]
    p = _principal("user", token)
    assert p.workspace_name == "Claims" and p.role_name == "Builder"
    assert [w["workspace_name"] for w in store.my_workspaces(p)] == ["Claims", "Default"]
    switched = store.switch_workspace(p, auth_db["default"])
    assert switched.workspace_id == auth_db["default"] and switched.role_name == "Viewer"
    stranger = store.create_workspace("Stranger", _key(key_id="k8"))["id"]
    assert _err(store.switch_workspace, switched, stranger).code == "not_member"
    store.switch_workspace(switched, claims)
    store.update_workspace(claims, disabled=True)
    moved = _principal("user", token)
    assert moved is not None and moved.workspace_id == auth_db["default"]  # the session moves
    store.set_memberships(uid, [{"workspace_id": claims, "role_id": auth_db["roles"]["builder"]}])
    assert _principal("user", token) is None  # no enabled workspace left: the session ends


def test_disabling_deleting_and_password_changes_end_sessions(auth_db):
    uid = _user(auth_db, "pat@example.com")
    a = store.login("user", "pat@example.com", USER_PW)["token"]
    b = store.login("user", "pat@example.com", USER_PW)["token"]
    store.change_password(_principal("user", a), USER_PW, NEW_PW)
    assert _principal("user", a) is not None and _principal("user", b) is None
    assert _err(store.change_password, _principal("user", a), USER_PW, NEW_PW).code == "current_password"
    store.set_user_status(uid, disabled=True)
    assert _principal("user", a) is None
    assert _err(store.login, "user", "pat@example.com", NEW_PW).code == "disabled"
    store.set_user_status(uid, disabled=False)
    c = store.login("user", "pat@example.com", NEW_PW)["token"]
    assert store.delete_user(uid)["result"] == "anonymised"  # they had signed in
    assert _principal("user", c) is None
    never = store.create_user("new@example.com", "", [{"workspace_id": auth_db["default"],
                                                       "role_id": auth_db["roles"]["viewer"]}])
    assert store.delete_user(never["id"])["result"] == "deleted"
    assert [u["email"] for u in store.list_users(include_deleted=True)] == [f"deleted-{uid}@deleted.invalid"]


def test_a_reset_link_sets_a_new_password(auth_db):
    uid = _user(auth_db, "pat@example.com")
    link = store.issue_link(uid)
    assert link["kind"] == "reset" and link["link"].startswith("/reset-password/")
    store.accept_link(link["link"].rsplit("/", 1)[1], NEW_PW)
    assert store.login("user", "pat@example.com", NEW_PW)["token"]
    assert _err(store.login, "user", "pat@example.com", USER_PW).code == "credentials"


def test_custom_roles(auth_db):
    role = store.create_role("Chat only", ["chat.use", "bogus"])
    assert role["permissions"] == ["chat.use"] and not role["system"]
    assert _err(store.create_role, "chat ONLY", ["chat.use"]).code == "duplicate"
    assert _err(store.create_role, "Nothing", ["bogus"]).code == "permissions"
    assert _err(store.update_role, auth_db["roles"]["viewer"], name="Mine").code == "system_role"
    store.update_role(role["id"], permissions=["chat.use", "agents.view"])
    _user(auth_db, "pat@example.com", role="viewer")
    uid = store.list_users()[0]["id"]
    store.set_memberships(uid, [{"workspace_id": auth_db["default"], "role_id": role["id"]}])
    p = _principal("user", store.login("user", "pat@example.com", USER_PW)["token"])
    assert p.role_name == "Chat only" and p.permissions == frozenset({"chat.use", "agents.view"})
    assert _err(store.delete_role, role["id"]).code == "in_use"
    assert store.delete_role(role["id"], reassign_to=auth_db["roles"]["viewer"])["reassigned"] == 1
    assert _principal("user", store.login("user", "pat@example.com", USER_PW)["token"]).role_name == "Viewer"


def test_the_bootstrap_admin_must_change_their_password(auth_db, monkeypatch):
    assert store.ensure_bootstrap_admin() is None  # nothing configured
    monkeypatch.setenv("ADMIN_EMAIL", "Root@Example.com")
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", ADMIN_PW)
    assert store.ensure_bootstrap_admin()
    assert store.ensure_bootstrap_admin() is None  # only once
    res = store.login("admin", "root@example.com", ADMIN_PW)
    assert res["must_change_password"] is True
    admin = _principal("admin", res["token"])
    assert admin.is_admin and admin.must_change_password and admin.workspace_id is None
    store.change_password(admin, ADMIN_PW, NEW_PW + "x")
    assert not _principal("admin", res["token"]).must_change_password


def test_the_last_admin_and_yourself_are_protected(auth_db):
    root = store.create_admin_with_password("root@example.com", ADMIN_PW)
    me = Principal(kind="admin", id=root["id"], email="root@example.com")
    with use_principal(me):
        assert _err(store.update_admin, root["id"], disabled=True).code == "self"
        assert _err(store.delete_admin, root["id"]).code == "self"
        other = store.create_admin("ops@example.com")
        assert other["status"] == "invited" and other["link"].startswith("/invite/")
    with use_principal(Principal(kind="admin", id=other["id"], email="ops@example.com")):
        assert _err(store.delete_admin, root["id"]).code == "last_admin"  # the invited one is not active
    store.accept_link(other["link"].rsplit("/", 1)[1], ADMIN_PW + "!")
    with use_principal(me):
        assert store.update_admin(other["id"], disabled=True)["status"] == "disabled"


def test_the_audit_log_records_actions(auth_db):
    with use_principal(Principal(kind="admin", id="a1", email="root@example.com")):
        created = store.create_user("pat@example.com", "", [{"workspace_id": auth_db["default"],
                                                             "role_id": auth_db["roles"]["viewer"]}])
    store.accept_link(created["link"].rsplit("/", 1)[1], USER_PW)
    _err(store.login, "user", "pat@example.com", "wrong guess!!", ip="10.1.1.1")
    made = store.audit_log(action="user_create")["items"][0]
    assert made["actor_email"] == "root@example.com" and made["target_id"] == created["id"]
    auth = store.audit_log(action="auth")["items"]
    assert {(e["action"], e["outcome"]) for e in auth} >= {("user_invite_accept", "ok"), ("user_login", "failed")}
    failed = next(e for e in auth if e["outcome"] == "failed")
    assert failed["ip"] == "10.1.1.1" and failed["detail"] == {"reason": "password"}
    assert store.audit_event(made["id"])["action"] == "user_create"
    assert store.overview()["sign_in_failures_24h"] == 1


# --------------------------------------------------------------------------- scoping
@pytest.fixture
def scoped_workflows(auth_db, monkeypatch):
    """The workflow engine on a temporary database with workspace scoping on."""
    from app.services.workflow_engine import engine as wf_engine

    path = os.path.join(tempfile.mkdtemp(prefix="scoped_"), "w.db").replace("\\", "/")
    eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    wf_engine._Base.metadata.create_all(bind=eng)
    monkeypatch.setattr(wf_engine, "_engine", eng)
    monkeypatch.setattr(wf_engine, "_Session", sessionmaker(autocommit=False, autoflush=False, bind=eng))
    scoping.register(wf_engine._WorkflowRecord, wf_engine._DeletedWorkflowRecord)
    scoping.install()
    yield wf_engine
    eng.dispose()


def test_rows_are_invisible_across_workspaces(scoped_workflows, auth_db):
    from app.services.workflow_engine.models import StepType, WorkflowDefinition, WorkflowStep

    def wf(name):
        return WorkflowDefinition(name=name, steps=[WorkflowStep(id="s", type=StepType.TOOL,
                                                                 config={"tool_name": "t"})], entry_step="s")

    claims = store.create_workspace("Claims", _key())["id"]
    with use_workspace(claims):
        scoped_workflows.save_workflow(wf("claims_flow"))
        assert [w.name for w in scoped_workflows.list_workflows()] == ["claims_flow"]
    with use_workspace(auth_db["default"]):  # the same statements, now in another workspace
        assert scoped_workflows.get_workflow("claims_flow") is None
        assert scoped_workflows.list_workflows() == []
    scoped_workflows.save_workflow(wf("made_at_boot"))  # outside any workspace
    assert scoping.count_rows(auth_db["default"]) == {"workflow_definitions": 1}
    assert scoping.count_rows(claims) == {"workflow_definitions": 1}
    with use_workspace(auth_db["default"]):
        assert [w.name for w in scoped_workflows.list_workflows()] == ["made_at_boot"]
    with use_workspace(claims):
        assert [w.name for w in scoped_workflows.list_workflows()] == ["claims_flow"]
        assert scoped_workflows.get_workflow("made_at_boot") is None
    assert _err(store.delete_workspace, claims).code == "has_data"


# --------------------------------------------------------------------------- HTTP
@pytest.fixture
def http(auth_db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app

    from app.dependencies import get_ai_client

    monkeypatch.setattr(settings, "CORS_ORIGINS", "*")
    app.dependency_overrides[get_ai_client] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.pop(get_ai_client, None)


def _sign_in(http, kind, email, password):
    path = "/api/admin/auth/login" if kind == "admin" else "/api/auth/login"
    r = http.post(path, json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r


def _ready_admin(email="root@example.com"):
    """An active admin who has already changed the initial password."""
    store.create_admin_with_password(email, ADMIN_PW)
    p = _principal("admin", store.login("admin", email, ADMIN_PW)["token"])
    store.change_password(p, ADMIN_PW, NEW_PW + "x")
    return email, NEW_PW + "x"


@pytest.mark.real_auth
def test_the_api_needs_a_session_and_the_role_decides(http, auth_db):
    assert http.get("/api/agents").status_code == 401
    assert http.get("/api/no-such-endpoint").json()["code"] == "no_policy"
    assert http.get("/api/settings/public").status_code == 200
    _user(auth_db, "pat@example.com", role="viewer")
    _sign_in(http, "user", "pat@example.com", USER_PW)
    assert http.get("/api/auth/check").status_code == 204
    assert http.get("/api/settings").status_code == 200  # settings.view
    denied = http.post("/api/agents", json={})
    assert denied.status_code == 403 and denied.json()["code"] == "forbidden"
    assert denied.json()["needs"] == ["agents.manage"] and denied.json()["role"] == "Viewer"
    assert http.put("/api/settings", json={}).status_code == 401  # admins only
    session = http.get("/api/auth/session").json()
    assert session["user"]["workspace"]["role_name"] == "Viewer" and session["admin"] is None
    http.post("/api/auth/logout")
    assert http.get("/api/settings").status_code == 401


@pytest.mark.real_auth
def test_cross_site_writes_are_refused_but_the_dev_proxy_is_same_site(http, auth_db):
    _user(auth_db, "pat@example.com")
    _sign_in(http, "user", "pat@example.com", USER_PW)
    evil = http.post("/api/auth/logout", headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403 and evil.json()["code"] == "csrf"
    proxied = http.post("/api/auth/logout", headers={"Origin": "http://localhost:5173", "Host": "backend:8000",
                                                     "X-Forwarded-Host": "localhost:5173"})
    assert proxied.status_code == 200  # CORS_ORIGINS is "*" and the wildcard grants nothing; the proxy host does


@pytest.mark.real_auth
def test_the_policy_endpoint_is_the_servers_rule_table(http):
    body = http.get("/api/auth/policy").json()
    assert body["rules"] == json.loads(json.dumps(permissions.export_rules()))
    assert {p["key"] for p in body["permissions"]} == set(permissions.PERMISSION_KEYS)


@pytest.mark.real_auth
def test_the_chat_role_can_talk_to_agents_but_not_design_them(http, auth_db):
    role = store.create_role("Chat", ["chat.use"])
    _user(auth_db, "pat@example.com", role="viewer")
    store.set_memberships(store.list_users()[0]["id"], [{"workspace_id": auth_db["default"], "role_id": role["id"]}])
    _sign_in(http, "user", "pat@example.com", USER_PW)
    assert http.post("/api/chat/completions", json={}).status_code == 422  # past the policy, then the body check
    assert http.post("/api/agents", json={}).status_code == 403
    assert http.get("/api/agents").status_code == 403


@pytest.mark.real_auth
def test_the_admin_portal_flow(http, auth_db, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "root@example.com")
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", ADMIN_PW)
    store.ensure_bootstrap_admin()
    first = _sign_in(http, "admin", "root@example.com", ADMIN_PW)
    assert first.json()["must_change_password"] is True
    assert http.get("/api/admin/overview").json()["code"] == "password_change_required"
    assert http.post("/api/admin/auth/password", json={"current_password": ADMIN_PW,
                                                       "new_password": NEW_PW + "x"}).status_code == 200
    assert http.get("/api/admin/overview").status_code == 200
    made = http.post("/api/admin/users", json={"email": "pat@example.com", "memberships": [
        {"workspace_id": auth_db["default"], "role_id": auth_db["roles"]["operator"]}]})
    assert made.status_code == 201, made.text
    token = made.json()["link"].rsplit("/", 1)[1]
    assert http.get(f"/api/auth/links/{token}").json()["email"] == "pat@example.com"
    accepted = http.post(f"/api/auth/links/{token}", json={"password": USER_PW})
    assert accepted.status_code == 200 and accepted.json()["account"] == "user"
    session = http.get("/api/auth/session").json()
    assert session["user"]["email"] == "pat@example.com" and session["admin"] is None  # one person per browser
    assert http.get("/api/admin/overview").status_code == 401


@pytest.mark.real_auth
def test_a_user_sign_in_ends_another_persons_admin_session(http, auth_db):
    email, pw = _ready_admin()
    _sign_in(http, "admin", email, pw)
    admin_token = http.cookies.get(acfg.ADMIN_COOKIE)
    assert http.get("/api/admin/overview").status_code == 200
    _user(auth_db, "pat@example.com")
    _sign_in(http, "user", "pat@example.com", USER_PW)
    assert acfg.ADMIN_COOKIE not in http.cookies and _principal("admin", admin_token) is None
    assert http.put("/api/settings", json={}).status_code == 401
    assert http.post("/api/settings/reset", json={}).status_code == 401


@pytest.mark.real_auth
def test_an_admin_sign_in_ends_another_persons_user_session(http, auth_db):
    _user(auth_db, "pat@example.com")
    _sign_in(http, "user", "pat@example.com", USER_PW)
    user_token = http.cookies.get(acfg.USER_COOKIE)
    email, pw = _ready_admin()
    _sign_in(http, "admin", email, pw)
    assert acfg.USER_COOKIE not in http.cookies and _principal("user", user_token) is None
    assert http.get("/api/admin/overview").status_code == 200


@pytest.mark.real_auth
def test_mixed_cookies_grant_no_admin_rights(http, auth_db):
    email, pw = _ready_admin()
    admin_token = store.login("admin", email, pw)["token"]
    _user(auth_db, "pat@example.com")
    user_token = store.login("user", "pat@example.com", USER_PW)["token"]
    http.cookies.set(acfg.ADMIN_COOKIE, admin_token)
    http.cookies.set(acfg.USER_COOKIE, user_token)
    assert http.put("/api/settings", json={}).status_code == 401
    assert http.post("/api/settings/reset", json={}).status_code == 401
    assert http.get("/api/admin/overview").status_code == 401
    assert http.get("/api/admin/users").status_code == 401
    assert http.get("/api/auth/session").json()["admin"] is None


@pytest.mark.real_auth
def test_the_same_person_keeps_both_sessions(http, auth_db):
    email, pw = _ready_admin("pat@example.com")
    _user(auth_db, "pat@example.com")
    _sign_in(http, "admin", email, pw)
    _sign_in(http, "user", "pat@example.com", USER_PW)
    assert acfg.ADMIN_COOKIE in http.cookies and acfg.USER_COOKIE in http.cookies
    session = http.get("/api/auth/session").json()
    assert session["admin"]["email"] == "pat@example.com" and session["user"]["email"] == "pat@example.com"
    assert http.get("/api/admin/overview").status_code == 200
