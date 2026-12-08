"""One workflow worker per workspace (``app.auth.workers`` and the supervisor in ``services/workflow_worker.py``).

No Temporal and no Google Cloud: worker processes are fakes, and the auth database is a temporary one with the
Default workspace. The child environment never carries credential material, and a credential-fingerprint change
restarts the child."""
from __future__ import annotations

import json
import os
import time

import pytest

from app.auth import context as auth_context
from app.auth import store, workers
from app.auth.context import use_workspace
from app.auth.workers import WorkerSpec, WorkerStatus
from app.config import settings
from app.services import workflow_worker as ww
from tests.test_auth import auth_db  # noqa: F401 - a fixture

BASE = "dynamic-workflows-worker"
CLAIMS = "0a1b2c3d-claims-workspace"


@pytest.fixture(autouse=True)
def _base_queue(monkeypatch):
    monkeypatch.delenv("DEPLOYMENT_NAME", raising=False)
    monkeypatch.delenv("APP_WORKSPACE_ID", raising=False)
    monkeypatch.setattr(settings, "DEPLOYMENT_NAME", BASE)
    workers.forget_default_workspace()
    yield
    workers.forget_default_workspace()
    auth_context.set_process_workspace(None)


@pytest.fixture
def default_ws(auth_db):  # noqa: F811
    """A temporary auth database with the Default workspace; returns its id."""
    workers.forget_default_workspace()
    return auth_db["default"]


# --------------------------------------------------------------------------- queue names
def test_the_default_workspace_keeps_the_existing_queue(default_ws, monkeypatch):
    assert workers.deployment_name(None) == BASE
    assert workers.deployment_name(default_ws) == BASE
    assert workers.deployment_name(CLAIMS) == f"{BASE}-0a1b2c3d"
    monkeypatch.setenv("DEPLOYMENT_NAME", "vm-worker")  # the environment wins over settings
    assert workers.deployment_name(CLAIMS) == "vm-worker-0a1b2c3d"
    monkeypatch.setattr(settings, "DEPLOYMENT_NAME", "")
    monkeypatch.delenv("DEPLOYMENT_NAME")
    assert workers.base_deployment() == "default"


def test_the_current_deployment_follows_the_workspace(default_ws):
    assert workers.current_deployment_name() == BASE
    with use_workspace(CLAIMS):
        assert workers.current_deployment_name() == f"{BASE}-0a1b2c3d"
    auth_context.set_process_workspace("fedcba98-other")  # a per-workspace worker process
    assert workers.current_deployment_name() == f"{BASE}-fedcba98"
    with use_workspace(default_ws):
        assert workers.current_deployment_name() == BASE  # the caller's workspace beats the process's


# --------------------------------------------------------------------------- which workers run
def test_files_are_grouped_by_the_workspace_that_owns_them(default_ws, tmp_path, monkeypatch):
    for name in ("workflow_claims_review.py", "workflow_onboarding.py", "workflow_legacy.py", "helpers.py"):
        (tmp_path / name).write_text("# compiled\n", encoding="utf-8")
    monkeypatch.setattr(workers, "_workflow_owners", lambda: {"claims_review": CLAIMS, "onboarding": None})
    assert workers.files_by_workspace(tmp_path) == {
        CLAIMS: ["workflow_claims_review.py"],
        default_ws: ["workflow_legacy.py", "workflow_onboarding.py"],  # no record or no owner: the Default workspace
    }
    assert workers.files_by_workspace(tmp_path / "missing") == {}


def test_only_workspaces_with_a_key_and_published_workflows_get_a_worker():
    workspaces = [{"id": "default-ws", "name": "Default", "is_default": True},
                  {"id": CLAIMS, "name": "Claims"},
                  {"id": "nokey-ws", "name": "No key"},
                  {"id": "idle-ws", "name": "Idle"},
                  {"id": "off-ws", "name": "Off", "disabled": True}]
    keys = {"default-ws": "a" * 40, CLAIMS: "b" * 16, "nokey-ws": None, "idle-ws": "c" * 16, "off-ws": "d" * 16}
    files = {"default-ws": ["workflow_b.py", "workflow_a.py"], CLAIMS: ["workflow_c.py"], "nokey-ws": ["workflow_d.py"],
             "off-ws": ["workflow_e.py"]}
    specs = workers.desired_workers(workspaces, keys, files)
    assert specs == [WorkerSpec("default-ws", "Default", BASE, "a" * 16, ("workflow_a.py", "workflow_b.py")),
                     WorkerSpec(CLAIMS, "Claims", f"{BASE}-0a1b2c3d", "b" * 16, ("workflow_c.py",))]


def test_a_change_of_key_or_workflow_needs_a_new_process():
    spec = WorkerSpec(CLAIMS, "Claims", f"{BASE}-0a1b2c3d", "b" * 16, ("workflow_c.py",))
    assert spec.same_process(WorkerSpec(CLAIMS, "Renamed", f"{BASE}-0a1b2c3d", "b" * 16, ("workflow_c.py",)))
    assert not spec.same_process(WorkerSpec(CLAIMS, "Claims", f"{BASE}-0a1b2c3d", "e" * 16, ("workflow_c.py",)))
    assert not spec.same_process(WorkerSpec(CLAIMS, "Claims", f"{BASE}-0a1b2c3d", "b" * 16,
                                            ("workflow_c.py", "workflow_d.py")))
    assert not spec.same_process(None)


# --------------------------------------------------------------------------- status
def test_status_round_trips_and_goes_stale(default_ws, tmp_path, monkeypatch):
    assert workers.read_status(tmp_path)["workers"] == []
    workers.write_status([WorkerStatus(CLAIMS, "Claims", f"{BASE}-0a1b2c3d", "running", 4242, ["claims_review"],
                                       "2026-12-08T10:00:00+00:00")], directory=tmp_path)
    data = workers.read_status(tmp_path)
    assert data["enabled"] is True and "stale" not in data and data["updated_at"]
    [w] = data["workers"]
    assert (w["workspace_id"], w["state"], w["pid"], w["workflows"]) == (CLAIMS, "running", 4242, ["claims_review"])
    assert not list(tmp_path.glob("*.tmp"))  # written atomically
    old = time.time() - workers.STALE_AFTER_SECONDS - 5
    os.utime(tmp_path / workers.STATUS_FILE, (old, old))
    assert workers.read_status(tmp_path)["stale"] is True
    (tmp_path / workers.STATUS_FILE).write_text("[1, 2]", encoding="utf-8")
    monkeypatch.setenv("WORKFLOW_WORKER_ENABLED", "false")
    assert workers.read_status(tmp_path) == {"enabled": False, "updated_at": None, "workers": []}


def test_the_admin_view_of_one_workspaces_worker(default_ws, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKFLOWS_DIR", str(tmp_path))
    monkeypatch.setenv("WORKFLOW_WORKER_ENABLED", "true")
    (tmp_path / "workflow_claims_review.py").write_text("# compiled\n", encoding="utf-8")
    monkeypatch.setattr(workers, "_workflow_owners", lambda: {"claims_review": CLAIMS})
    idle = workers.worker_for(CLAIMS)
    assert idle["state"] == "idle" and idle["deployment"] == f"{BASE}-0a1b2c3d"
    assert idle["published_workflows"] == ["claims_review"]
    workers.write_status([WorkerStatus(CLAIMS, "Claims", f"{BASE}-0a1b2c3d", "crashed", None, restarts=2,
                                       last_error="Exited with code 1; retrying in 15s.")])
    view = workers.worker_for(CLAIMS)
    assert view["state"] == "crashed" and view["restarts"] == 2 and "retrying" in view["last_error"]
    assert workers.worker_for(default_ws)["published_workflows"] == []
    monkeypatch.setenv("WORKFLOW_WORKER_ENABLED", "false")
    (tmp_path / workers.STATUS_FILE).unlink()
    assert workers.worker_for(CLAIMS)["state"] == "stopped"  # workers switched off


# --------------------------------------------------------------------------- the supervisor
def test_the_child_environment_carries_no_credential(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_SA_JSON_B64", "c2VjcmV0LWtleS1tYXRlcmlhbA==")
    monkeypatch.setenv("WORKSPACE_KEY_JSON", '{"private_key": "THROWAWAY"}')
    monkeypatch.setattr(settings, "TEMPORAL_ADDRESS", "temporal:7233")
    monkeypatch.setattr(settings, "TEMPORAL_API_KEY", "")
    spec = WorkerSpec(CLAIMS, "Claims", f"{BASE}-0a1b2c3d", "b" * 16, ("workflow_c.py",))
    env = ww.child_environment(tmp_path, spec, spec.key_fingerprint)
    assert "GOOGLE_SA_JSON_B64" not in env and "WORKSPACE_KEY_JSON" not in env
    assert not any("THROWAWAY" in v or "c2VjcmV0" in v for v in env.values())
    assert env["APP_WORKSPACE_ID"] == CLAIMS and env["WORKER_KEY_FINGERPRINT"] == "b" * 16
    assert env["DEPLOYMENT_NAME"] == f"{BASE}-0a1b2c3d" and env["WORKFLOWS_DIR"] == str(tmp_path)
    assert json.loads(env["WORKER_WORKFLOW_FILES"]) == ["workflow_c.py"]
    assert env["TEMPORAL_ADDRESS"] == "temporal:7233" and "TEMPORAL_API_KEY" not in env
    default = ww.child_environment(tmp_path, WorkerSpec(None, "Default", BASE, "a" * 16), "a" * 16)
    assert default["APP_WORKSPACE_ID"] == "" and default["DEPLOYMENT_NAME"] == BASE


class _Proc:
    _next = 100

    def __init__(self):
        _Proc._next += 1
        self.pid, self.code, self.stopped = _Proc._next, None, False

    def poll(self):
        return self.code

    def terminate(self):
        self.code, self.stopped = -15, True

    send_signal = lambda self, sig: self.terminate()  # noqa: E731

    def wait(self, timeout=None):
        return self.code

    def kill(self):
        self.code = -9


@pytest.fixture
def supervisor(tmp_path, monkeypatch):
    state = {"desired": [], "spawned": []}

    def spawn(directory, spec, fingerprint):
        proc = _Proc()
        state["spawned"].append((spec, fingerprint, proc))
        return proc

    monkeypatch.setattr(ww, "_desired", lambda directory: list(state["desired"]))
    monkeypatch.setattr(ww, "_spawn_worker", spawn)
    state["sup"] = ww.Supervisor(tmp_path)
    return state


def test_a_credential_fingerprint_change_restarts_the_child(supervisor, tmp_path):
    spec = WorkerSpec(CLAIMS, "Claims", f"{BASE}-0a1b2c3d", "b" * 16, ("workflow_c.py",))
    supervisor["desired"] = [spec]
    sup = supervisor["sup"]
    sup.reconcile()
    [(started, fp, first)] = supervisor["spawned"]
    assert started == spec and fp == "b" * 16
    sup.reconcile()
    assert len(supervisor["spawned"]) == 1 and sup.statuses[CLAIMS].state == "running"  # unchanged: kept
    rotated = WorkerSpec(CLAIMS, "Claims", f"{BASE}-0a1b2c3d", "e" * 16, ("workflow_c.py",))
    supervisor["desired"] = [rotated]
    sup.reconcile()
    assert first.stopped and len(supervisor["spawned"]) == 2 and supervisor["spawned"][1][1] == "e" * 16
    second = supervisor["spawned"][1][2]
    sup.mark_changed([str(tmp_path / "workflow_c.py")])  # a republished file restarts its worker
    sup.reconcile()
    assert second.stopped and len(supervisor["spawned"]) == 3
    supervisor["desired"] = []
    sup.reconcile()
    assert supervisor["spawned"][2][2].stopped and sup.statuses[CLAIMS].state == "stopped"
    written = workers.read_status(tmp_path)["workers"]
    assert [(w["workspace_id"], w["state"]) for w in written] == [(CLAIMS, "stopped")]


def test_a_crashed_child_is_restarted_after_a_backoff(supervisor):
    spec = WorkerSpec(None, "Default", BASE, "a" * 16, ("workflow_a.py",))
    supervisor["desired"] = [spec]
    sup = supervisor["sup"]
    sup.reconcile()
    supervisor["spawned"][0][2].code = 1
    sup.reconcile()
    st = sup.statuses["__default__"]
    assert st.state == "crashed" and st.restarts == 1 and st.last_exit_code == 1
    assert st.last_error == f"Exited with code 1; retrying in {ww.BACKOFF[0]}s."
    assert len(supervisor["spawned"]) == 1  # not before the backoff
    sup.retry_at["__default__"] = 0
    sup.reconcile()
    assert len(supervisor["spawned"]) == 2 and st.state == "starting" and st.last_error  # the error stays visible


# --------------------------------------------------------------------------- the Default workspace
def test_a_worker_process_does_not_rewrite_the_default_workspace(default_ws, monkeypatch):
    from app.auth import models

    def fingerprint_of(ws):
        with store._db() as db:
            return db.get(models.Workspace, ws).key_fingerprint

    before = fingerprint_of(default_ws)
    monkeypatch.setattr(store, "_platform_identity", lambda: ("f" * 64, "claims-robot@… (platform)"))
    monkeypatch.setenv("APP_WORKSPACE_ID", CLAIMS)  # a worker running with the Claims workspace's credentials
    assert store.ensure_default_workspace() == default_ws
    assert fingerprint_of(default_ws) == before
    monkeypatch.delenv("APP_WORKSPACE_ID")  # the API process does keep it current
    assert store.ensure_default_workspace() == default_ws
    assert fingerprint_of(default_ws) == "f" * 64
