"""State shared by the worker supervisor, the API and the admin console about the
Temporal workers (one per workspace): task-queue names, which compiled workflow
file belongs to which workspace, the desired worker set and the status file.

One worker process serves exactly one workspace's credentials and one task queue;
the Default workspace keeps the bare ``DEPLOYMENT_NAME`` so workflows and remote
servers published before workspaces existed keep working, and the ``-<ws[:8]>``
suffix keeps queues distinct even when two workspaces point at the same project.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

logger = logging.getLogger(__name__)

STATUS_FILE = ".worker_status.json"
STALE_AFTER_SECONDS = 180
_BACKEND_DIR = Path(__file__).resolve().parents[2]
_default_ws_cache: Dict[str, Optional[str]] = {}


# --------------------------------------------------------------------------- queues
def base_deployment() -> str:
    env = (os.environ.get("DEPLOYMENT_NAME") or "").strip()
    if env:
        return env
    try:
        from app.config import settings

        return (settings.DEPLOYMENT_NAME or "").strip() or "default"
    except Exception:
        return "default"


def _default_workspace_id() -> Optional[str]:
    if "id" in _default_ws_cache:
        return _default_ws_cache["id"]
    ws_id: Optional[str] = None
    try:
        from app.auth.context import unscoped
        from app.auth.models import Workspace
        from app.database import SessionLocal

        with unscoped():
            db = SessionLocal()
            try:
                row = db.query(Workspace).filter(Workspace.is_default.is_(True)).first()
                ws_id = row.id if row is not None else None
            finally:
                db.close()
    except Exception as exc:
        logger.debug("default workspace lookup failed: %s", exc)
        return None
    if ws_id:
        _default_ws_cache["id"] = ws_id
    return ws_id


def forget_default_workspace() -> None:
    _default_ws_cache.clear()


def deployment_name(ws: Optional[str]) -> str:
    """Base queue for the Default workspace (or no workspace); ``<base>-<ws[:8]>`` otherwise."""
    base = base_deployment()
    if not ws or ws == _default_workspace_id():
        return base
    return f"{base}-{ws[:8]}"


def current_deployment_name() -> str:
    from app.auth.context import current_workspace_id

    return deployment_name(current_workspace_id())


# --------------------------------------------------------------------------- files
def workflows_dir() -> Path:
    raw = (os.environ.get("WORKFLOWS_DIR") or "").strip()
    if not raw:
        try:
            from app.config import settings

            raw = (settings.GENERATED_WORKFLOWS_DIR or "").strip()
        except Exception:
            raw = ""
    raw = raw or "../generated_workflows"
    p = Path(raw)
    if not p.is_absolute():
        p = (_BACKEND_DIR / p).resolve()
    return p


def _workflow_owners() -> Dict[str, Optional[str]]:
    """workflow name -> workspace id, from the workflow records (unscoped)."""
    owners: Dict[str, Optional[str]] = {}
    try:
        from sqlalchemy.orm import Session

        from app.auth.context import unscoped
        from app.services.workflow_engine import engine as wf_engine

        with unscoped():
            session = Session(bind=wf_engine._engine)
            try:
                for name, ws in session.query(wf_engine._WorkflowRecord.name, wf_engine._WorkflowRecord.workspace_id).all():
                    owners[name] = ws
            finally:
                session.close()
    except Exception as exc:
        logger.debug("workflow owners unavailable: %s", exc)
    return owners


def files_by_workspace(directory: Optional[Path] = None) -> Dict[Optional[str], List[str]]:
    """``workflow_<name>.py`` files grouped by owning workspace (no record -> Default)."""
    d = Path(directory) if directory else workflows_dir()
    if not d.is_dir():
        return {}
    owners = _workflow_owners()
    default_ws = _default_workspace_id()
    out: Dict[Optional[str], List[str]] = {}
    for f in sorted(d.glob("workflow_*.py")):
        name = f.stem[len("workflow_"):]
        ws = owners.get(name) or default_ws
        out.setdefault(ws, []).append(f.name)
    return out


# --------------------------------------------------------------------------- desired set
@dataclass(frozen=True)
class WorkerSpec:
    workspace_id: Optional[str]
    workspace_name: str
    deployment: str
    key_fingerprint: str  # 16 hex
    files: tuple = ()

    def same_process(self, other: Optional["WorkerSpec"]) -> bool:
        return other is not None and self.deployment == other.deployment and self.key_fingerprint == other.key_fingerprint and tuple(self.files) == tuple(other.files)


def desired_workers(workspaces: Iterable[Mapping[str, Any]], keys: Mapping[str, Optional[str]], files: Mapping[Optional[str], List[str]]) -> List[WorkerSpec]:
    """Pure: one worker per enabled workspace with a valid key and at least one file.

    ``workspaces``: dicts with ``id``, ``name``, ``disabled`` and optionally ``is_default``;
    ``keys``: workspace id -> credential fingerprint (None/empty = no usable key).
    """
    specs: List[WorkerSpec] = []
    default_id = next((w.get("id") for w in workspaces if w.get("is_default")), None)
    base = base_deployment()
    for w in workspaces:
        ws_id = w.get("id")
        if w.get("disabled"):
            continue
        fp = keys.get(ws_id) if ws_id is not None else None
        if not fp:
            continue
        ws_files = sorted(files.get(ws_id) or [])
        if not ws_files:
            continue
        deployment = base if (w.get("is_default") or ws_id == default_id) else f"{base}-{str(ws_id)[:8]}"
        specs.append(WorkerSpec(ws_id, w.get("name") or "", deployment, str(fp)[:16], tuple(ws_files)))
    return specs


# --------------------------------------------------------------------------- status file
@dataclass
class WorkerStatus:
    workspace_id: Optional[str]
    workspace_name: str = ""
    deployment: str = ""
    state: str = "starting"  # running | starting | crashed | stopped
    pid: Optional[int] = None
    workflows: List[str] = field(default_factory=list)
    started_at: Optional[str] = None
    restarts: int = 0
    last_exit_code: Optional[int] = None
    last_error: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)


def _status_path(directory: Optional[Path] = None) -> Path:
    return (Path(directory) if directory else workflows_dir()) / STATUS_FILE


def write_status(statuses: Iterable[WorkerStatus], enabled: bool = True, directory: Optional[Path] = None) -> None:
    path = _status_path(directory)
    data = {
        "enabled": bool(enabled),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "workers": [asdict(s) for s in statuses],
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        logger.debug("worker status not written: %s", exc)


def read_status(directory: Optional[Path] = None) -> Dict[str, Any]:
    path = _status_path(directory)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except (OSError, ValueError):
        return {"enabled": _enabled(), "updated_at": None, "workers": []}
    data.setdefault("workers", [])
    try:
        age = time.time() - path.stat().st_mtime
        if age > STALE_AFTER_SECONDS:
            data["stale"] = True
    except OSError:
        pass
    return data


def _enabled() -> bool:
    raw = os.environ.get("WORKFLOW_WORKER_ENABLED")
    if raw is not None:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    try:
        from app.config import settings

        return bool(settings.WORKFLOW_WORKER_ENABLED)
    except Exception:
        return True


def worker_for(ws: Optional[str]) -> Dict[str, Any]:
    """Admin view of one workspace's worker."""
    status = read_status()
    deployment = deployment_name(ws)
    files = files_by_workspace().get(ws if ws else _default_workspace_id(), [])
    entry = next((w for w in status.get("workers", []) if w.get("workspace_id") == ws or w.get("deployment") == deployment), None)
    enabled = bool(status.get("enabled", _enabled()))
    view: Dict[str, Any] = {
        "enabled": enabled,
        "stale": bool(status.get("stale", False)),
        "deployment": deployment,
        "published_workflows": [f[len("workflow_"):-3] for f in files],
        "updated_at": status.get("updated_at"),
    }
    if entry is None:
        view.update({"state": "idle" if enabled else "stopped", "pid": None, "started_at": None, "restarts": 0, "last_error": None})
    else:
        view.update({k: entry.get(k) for k in ("state", "pid", "started_at", "restarts", "last_error")})
    return view
