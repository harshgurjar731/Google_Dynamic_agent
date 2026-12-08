"""Settings → Cleanup (app.cleanup, routes/cleanup): targets run in order, one failure does not stop the rest, the
baseline is restored, and the API refuses unconfirmed, empty, busy or unauthorised requests. Nothing touches the real
database or Google Cloud; the real purges (Google Cloud, Neo4j, Tool Service) are not exercised."""
from __future__ import annotations

import asyncio
import os
import tempfile

import pytest
from sqlalchemy import create_engine, text

import app.cleanup
from app import database, db_setup
from app.cleanup import targets


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def fake(monkeypatch):
    """Three fake targets; the middle one fails. Records the purge order and the seed restore."""
    log = []

    def target(tid, fail_count=False, fail_purge=False, removed=1):
        async def count():
            if fail_count:
                raise RuntimeError(f"{tid} cannot be counted")
            return removed

        async def purge():
            log.append(tid)
            if fail_purge:
                raise RuntimeError(f"{tid} broke")
            return {"removed": removed, "errors": []}

        return targets.Target(tid, tid.title(), f"All the {tid}.", "build", False, count, purge)

    fakes = [target("first", removed=3), target("middle", fail_count=True, fail_purge=True), target("last", removed=2)]
    monkeypatch.setattr(targets, "TARGETS", fakes)
    monkeypatch.setattr(targets, "_BY_ID", {t.id: t for t in fakes})
    monkeypatch.setattr(app.cleanup, "TARGETS", fakes)
    monkeypatch.setattr(targets, "busy", lambda: [])
    monkeypatch.setattr(db_setup, "prepare_database", lambda **kw: log.append(("seeds", kw)))
    return log


@pytest.fixture
def engine(monkeypatch):
    """A temporary SQLite engine standing in for the platform database."""
    path = os.path.join(tempfile.mkdtemp(prefix="cleanup_"), "c.db").replace("\\", "/")
    eng = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(database, "engine", eng)
    yield eng
    eng.dispose()


# --------------------------------------------------------------------------- running and previewing
def test_targets_run_in_registry_order_and_carry_on_after_a_failure(fake):
    out = run(targets.run(["last", "first", "middle", "first"]))
    assert fake[:3] == ["first", "middle", "last"]  # registry order, each once
    assert fake[3] == ("seeds", {"seed_rules": True})  # the baseline is restored
    assert out["ok"] is False
    assert out["results"]["first"]["ok"] and out["results"]["first"]["removed"] == 3
    assert out["results"]["middle"] == {**out["results"]["middle"], "ok": False, "errors": ["middle broke"]}
    assert out["results"]["last"]["ok"]


def test_a_failed_seed_restore_is_reported(fake, monkeypatch):
    def broken(**kw):
        raise RuntimeError("no database")

    monkeypatch.setattr(db_setup, "prepare_database", broken)
    out = run(targets.run(["first"]))
    assert out["ok"] is False and out["results"]["_seeds"]["errors"] == ["no database"]


def test_an_unknown_target_is_refused(fake):
    with pytest.raises(ValueError, match="Unknown cleanup target"):
        run(targets.run(["first", "everything_else"]))
    assert fake == []


def test_the_preview_reports_count_errors_per_target(fake):
    out = run(targets.preview())
    rows = {r["id"]: r for r in out["targets"]}
    assert rows["first"]["count"] == 3 and rows["first"]["error"] is None
    assert rows["middle"]["count"] is None and rows["middle"]["error"] == "middle cannot be counted"
    assert out["busy"] == []


# --------------------------------------------------------------------------- helpers
def test_clear_tables_skips_missing_tables(engine):
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE rules (id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO rules (id) VALUES (1), (2)"))
    assert targets._clear_tables("rules", "no_such_table") == 2
    assert targets._count_rows("rules") == 0
    assert targets._count_rows("no_such_table") == 0


def test_forget_annotations_keeps_the_platform_agents_annotations(engine):
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE ontology_annotations (id INTEGER PRIMARY KEY, subject_type TEXT, "
                          "subject_id TEXT)"))
        conn.execute(text("INSERT INTO ontology_annotations (subject_type, subject_id) VALUES "
                          "('agent', 'platform-helper'), ('agent', 'user-1'), ('agent', 'user-2'), "
                          "('tool', 'x'), ('workflow', 'w')"))
    assert targets._forget_annotations("agent", "tool", keep=["platform-helper"]) == 3
    with engine.connect() as conn:
        left = conn.execute(text("SELECT subject_type, subject_id FROM ontology_annotations ORDER BY id")).fetchall()
    assert [tuple(r) for r in left] == [("agent", "platform-helper"), ("workflow", "w")]
    assert targets._forget_annotations() == 0


# --------------------------------------------------------------------------- API
@pytest.fixture
def client(fake):
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)  # no lifespan


def test_the_api_requires_the_confirmation_phrase_and_the_preview_names_it(client, fake):
    preview = client.get("/api/settings/cleanup").json()
    assert preview["confirm_phrase"] == "DELETE" and len(preview["targets"]) == 3
    resp = client.post("/api/settings/cleanup", json={"targets": ["first"], "confirm": "delete"})
    assert resp.status_code == 400 and "DELETE" in resp.json()["detail"]
    assert fake == []


def test_the_api_requires_something_to_delete(client, fake):
    resp = client.post("/api/settings/cleanup", json={"targets": [], "confirm": "DELETE"})
    assert resp.status_code == 400 and "at least one" in resp.json()["detail"]
    resp = client.post("/api/settings/cleanup", json={"targets": ["nope"], "confirm": "DELETE"})
    assert resp.status_code == 400 and "Unknown cleanup target" in resp.json()["detail"]


def test_everything_runs_every_target(client, fake):
    resp = client.post("/api/settings/cleanup", json={"everything": True, "confirm": "DELETE"})
    assert resp.status_code == 200
    assert set(resp.json()["results"]) == {"first", "middle", "last"}
    assert fake[:3] == ["first", "middle", "last"]


def test_the_api_refuses_while_runs_are_in_progress(client, fake, monkeypatch):
    monkeypatch.setattr(targets, "busy", lambda: [{"kind": "run", "id": "r1", "title": "Plan loans"}])
    resp = client.post("/api/settings/cleanup", json={"targets": ["first"], "confirm": "DELETE"})
    assert resp.status_code == 409
    assert resp.json()["running"][0]["id"] == "r1" and "1 run(s)" in resp.json()["message"]
    assert fake == []


def test_wiping_the_vault_needs_the_vault_admin_token(client, fake, monkeypatch):
    async def count():
        return 0

    async def purge():
        fake.append("vault")
        return {"removed": 0}

    vault = targets.Target("vault", "Vault", "Secrets.", "governance", False, count, purge)
    monkeypatch.setattr(targets, "_BY_ID", {**targets._BY_ID, "vault": vault})
    monkeypatch.setattr(targets, "TARGETS", targets.TARGETS + [vault])
    monkeypatch.setenv("VAULT_ADMIN_TOKEN", "unlock")
    body = {"targets": ["vault"], "confirm": "DELETE"}
    assert client.post("/api/settings/cleanup", json=body).status_code == 401
    assert fake == []
    resp = client.post("/api/settings/cleanup", json=body, headers={"X-Vault-Token": "unlock"})
    assert resp.status_code == 200 and fake[0] == "vault"
    # Other targets do not need the token.
    assert client.post("/api/settings/cleanup", json={"targets": ["first"], "confirm": "DELETE"}).status_code == 200


# --------------------------------------------------------------------------- registry
def test_every_real_target_is_registered_exactly_once():
    ids = [t.id for t in app.cleanup.targets.TARGETS]
    assert len(ids) == len(set(ids))
    assert ids == ["conversations", "agents", "workflows", "tools", "connectors", "libraries", "processes", "rules",
                   "safety", "vault", "remote_servers", "history", "uploads", "settings", "ontology"]
    for t in app.cleanup.targets.TARGETS:
        assert t.title and t.description and callable(t.count) and callable(t.purge)
        assert t.group in ("activity", "build", "knowledge", "governance", "deployment", "platform")
