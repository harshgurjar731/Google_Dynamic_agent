"""Temporal worker supervisor, started by ``main.lifespan`` as a subprocess when
``WORKFLOW_WORKER_ENABLED``.

Runs one child (``_worker_inner.py``) per platform workspace that has compiled
workflow files and usable Google credentials, each on that workspace's task queue.
Children are restarted when their file set or credential fingerprint changes and
when they crash (backoff 5, 15, 30, 60, 120, 300 s); every child's state goes to
``<workflows dir>/.worker_status.json`` for the admin console.

The child's environment carries ``WORKFLOWS_DIR``, ``DEPLOYMENT_NAME``,
``APP_WORKSPACE_ID``, ``WORKER_WORKFLOW_FILES`` and the ``TEMPORAL_*`` settings,
never the credential itself (the child reads it from the database).

A fresh process per reload is required: importing a workflow module twice in one
process registers its activities twice.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

try:
    from dotenv import load_dotenv

    load_dotenv(_BACKEND_DIR / ".env", override=False)
except Exception:  # pragma: no cover
    pass

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("worker-supervisor")

RECONCILE_SECONDS = 30
BACKOFF = (5, 15, 30, 60, 120, 300)
HEALTHY_RUN_SECONDS = 600
START_FAILURE_RETRY = 300
KILL_WAIT_SECONDS = 8
TEMPORAL_ENV = ("TEMPORAL_ADDRESS", "TEMPORAL_NAMESPACE", "TEMPORAL_TLS_CERT", "TEMPORAL_TLS_KEY", "TEMPORAL_TLS_CA", "TEMPORAL_API_KEY")
INNER = Path(__file__).resolve().with_name("_worker_inner.py")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class _Child:
    def __init__(self, spec: Any, proc: subprocess.Popen) -> None:
        self.spec = spec
        self.proc = proc
        self.started = time.monotonic()
        self.started_at = _now_iso()


# --------------------------------------------------------------------------- process helpers
def _register_shutdown(stop_event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    if os.name == "nt":
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop_event.set))
        return
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)


def _kill_process(proc: subprocess.Popen) -> Optional[int]:
    if proc.poll() is not None:
        return proc.returncode
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            proc.send_signal(signal.SIGTERM)
        return proc.wait(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.wait(timeout=5)
    except OSError:
        return proc.poll()


def child_environment(directory: Path, spec: Any, fingerprint: str) -> Dict[str, str]:
    """The child's environment: no credential material, only the workspace id and fingerprint."""
    from app.config import settings

    env = {k: v for k, v in os.environ.items() if k not in ("GOOGLE_SA_JSON_B64", "WORKSPACE_KEY_JSON")}
    env.update({
        "WORKFLOWS_DIR": str(directory),
        "DEPLOYMENT_NAME": spec.deployment,
        "APP_WORKSPACE_ID": spec.workspace_id or "",
        "WORKER_KEY_FINGERPRINT": fingerprint or "",
        "WORKER_WORKFLOW_FILES": json.dumps(list(spec.files)),
        "PYTHONUNBUFFERED": "1",
    })
    for key in TEMPORAL_ENV:
        value = getattr(settings, key, None)
        if value not in (None, ""):
            env[key] = str(value)
    return env


def _spawn_worker(directory: Path, spec: Any, fingerprint: str) -> subprocess.Popen:
    env = child_environment(directory, spec, fingerprint)
    logger.info("starting worker for workspace %s on %s (%d workflow file(s))", spec.workspace_name or spec.workspace_id, spec.deployment, len(spec.files))
    return subprocess.Popen([sys.executable, str(INNER)], env=env, cwd=str(_BACKEND_DIR))


# --------------------------------------------------------------------------- desired set
def _platform_fingerprint() -> Optional[str]:
    try:
        from app.providers.context import platform_context

        return (platform_context().fingerprint or "")[:16] or None
    except Exception as exc:
        logger.debug("platform credentials unavailable: %s", exc)
        return None


def _workspaces_and_keys() -> tuple:
    from app.auth.context import unscoped
    from app.auth.models import Workspace
    from app.database import SessionLocal

    with unscoped():
        db = SessionLocal()
        try:
            rows = db.query(Workspace).all()
            workspaces = [{"id": w.id, "name": w.name, "disabled": bool(w.disabled), "is_default": bool(w.is_default)} for w in rows]
            keys: Dict[str, Optional[str]] = {}
            platform_fp: Optional[str] = None
            for w in rows:
                if w.disabled:
                    continue
                if (w.key_source or "stored") == "platform" or (w.is_default and not w.key_ciphertext):
                    platform_fp = platform_fp or _platform_fingerprint()
                    keys[w.id] = platform_fp
                elif w.key_ciphertext and (w.key_status or "unchecked") != "invalid":
                    keys[w.id] = (w.key_fingerprint or "")[:16] or None
            return workspaces, keys
        finally:
            db.close()


def _desired(directory: Path) -> List[Any]:
    from app.auth import workers

    workspaces, keys = _workspaces_and_keys()
    files = workers.files_by_workspace(directory)
    return workers.desired_workers(workspaces, keys, files)


# --------------------------------------------------------------------------- supervisor
class Supervisor:
    def __init__(self, directory: Path) -> None:
        self.dir = directory
        self.children: Dict[str, _Child] = {}
        self.statuses: Dict[str, Any] = {}
        self.failures: Dict[str, int] = {}
        self.retry_at: Dict[str, float] = {}
        self.restart: set = set()
        self.wake = asyncio.Event()

    @staticmethod
    def _key(spec: Any) -> str:
        return spec.workspace_id or "__default__"

    def _status(self, spec: Any) -> Any:
        from app.auth import workers

        key = self._key(spec)
        st = self.statuses.get(key)
        if st is None:
            st = workers.WorkerStatus(workspace_id=spec.workspace_id, workspace_name=spec.workspace_name, deployment=spec.deployment)
            self.statuses[key] = st
        st.workspace_name, st.deployment = spec.workspace_name, spec.deployment
        st.workflows = [f[len("workflow_"):-3] for f in spec.files]
        return st

    def _stop(self, key: str, reason: str) -> None:
        child = self.children.pop(key, None)
        if child is None:
            return
        logger.info("stopping worker %s (%s)", child.spec.deployment, reason)
        code = _kill_process(child.proc)
        st = self.statuses.get(key)
        if st is not None:
            st.state, st.pid, st.last_exit_code = "stopped", None, code

    def reconcile(self) -> None:
        from app.auth import workers

        try:
            desired = {self._key(s): s for s in _desired(self.dir)}
        except Exception as exc:
            logger.warning("could not read the workspaces (%s); keeping the current workers", exc)
            return
        # stop unwanted, changed or restart-marked children
        for key, child in list(self.children.items()):
            want = desired.get(key)
            if want is None:
                self._stop(key, "no longer wanted")
            elif not want.same_process(child.spec):
                self._stop(key, "files or credentials changed")
            elif key in self.restart:
                self._stop(key, "workflow files changed")
        self.restart.clear()
        # detect crashes
        now = time.monotonic()
        for key, child in list(self.children.items()):
            code = child.proc.poll()
            if code is None:
                self._status(child.spec).state = "running"
                continue
            del self.children[key]
            ran = now - child.started
            n = 1 if ran > HEALTHY_RUN_SECONDS else self.failures.get(key, 0) + 1
            self.failures[key] = n
            delay = BACKOFF[min(n - 1, len(BACKOFF) - 1)]
            self.retry_at[key] = now + delay
            st = self._status(child.spec)
            st.state, st.pid, st.last_exit_code = "crashed", None, code
            st.last_error = f"Exited with code {code}; retrying in {delay}s."
            st.restarts += 1
            logger.warning("worker %s exited with code %s; retrying in %ss", child.spec.deployment, code, delay)
        # start missing
        for key, spec in desired.items():
            if key in self.children or self.retry_at.get(key, 0) > now:
                continue
            st = self._status(spec)
            try:
                proc = _spawn_worker(self.dir, spec, spec.key_fingerprint)
            except Exception as exc:
                st.state, st.last_error = "crashed", f"Could not start: {exc}"
                self.retry_at[key] = now + START_FAILURE_RETRY
                continue
            child = _Child(spec, proc)
            self.children[key] = child
            st.state, st.pid, st.started_at = "starting", proc.pid, child.started_at  # last_error kept for the admin view
        for key, st in self.statuses.items():
            if key not in desired and key not in self.children:
                st.state, st.pid = "stopped", None
        workers.write_status(self.statuses.values(), enabled=True, directory=self.dir)

    def mark_changed(self, changed: List[str]) -> None:
        names = {Path(p).name for p in changed}
        for key, child in self.children.items():
            if names & set(child.spec.files):
                self.restart.add(key)
        # new files for a workspace show up as a spec change at the next reconcile
        self.wake.set()

    def stop_all(self) -> None:
        from app.auth import workers

        for key in list(self.children):
            self._stop(key, "supervisor stopping")
        for st in self.statuses.values():
            st.state, st.pid = "stopped", None
        workers.write_status(self.statuses.values(), enabled=False, directory=self.dir)


async def _periodic(sup: Supervisor, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.to_thread(sup.reconcile)
        except Exception:
            logger.exception("reconcile failed")
        sup.wake.clear()
        waiter = asyncio.create_task(sup.wake.wait())
        stopper = asyncio.create_task(stop.wait())
        await asyncio.wait({waiter, stopper}, timeout=RECONCILE_SECONDS, return_when=asyncio.FIRST_COMPLETED)
        waiter.cancel()
        stopper.cancel()


async def _watch(sup: Supervisor, stop: asyncio.Event) -> None:
    try:
        from watchfiles import awatch
    except ImportError:
        logger.warning("watchfiles is not installed; workflow hot reload is off")
        return
    async for changes in awatch(str(sup.dir), stop_event=stop):
        py = [p for _, p in changes if p.endswith(".py")]
        if py:
            sup.mark_changed(py)


def _resolve_dir() -> Path:
    raw = os.environ.get("WORKFLOWS_DIR") or str(_BACKEND_DIR.parent / "generated_workflows")
    d = Path(raw)
    if not d.is_absolute():
        d = (_BACKEND_DIR / d).resolve()
    os.environ["WORKFLOWS_DIR"] = str(d)
    d.mkdir(parents=True, exist_ok=True)
    return d


async def _main() -> None:
    from app.db_setup import prepare_database

    directory = _resolve_dir()
    prepare_database(seed_rules=False)
    sup = Supervisor(directory)
    stop = asyncio.Event()
    _register_shutdown(stop)
    tasks = [asyncio.create_task(_periodic(sup, stop)), asyncio.create_task(_watch(sup, stop))]
    await stop.wait()
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.to_thread(sup.stop_all)


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
