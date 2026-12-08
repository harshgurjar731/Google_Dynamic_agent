"""The Temporal worker child for one workspace (08_google_cloud/04 "Worker").

Started by ``workflow_worker.py`` with ``WORKFLOWS_DIR``, ``DEPLOYMENT_NAME`` (the
task queue), ``APP_WORKSPACE_ID``, ``WORKER_WORKFLOW_FILES`` and the ``TEMPORAL_*``
settings in its environment. No key material is passed: the child resolves its
workspace's Google credentials from the database through the vault.

It imports its assigned ``workflow_*.py`` modules *by name* with the workflows
folder on ``sys.path`` (the workflow sandbox re-imports each workflow module by
name, so a file-path import alone fails validation), collects the classes marked
``__temporal_workflow_definition`` and the functions marked
``__temporal_activity_definition`` (de-duplicated by activity name), connects and
runs a ``Worker`` on its queue until SIGTERM.

A fresh process per reload is deliberate: re-importing a module in the same
process registers its activities twice.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import importlib
import json
import logging
import os
import signal
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

_BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

try:
    from dotenv import load_dotenv

    load_dotenv(_BACKEND_DIR / ".env", override=False)  # the supervisor's variables win
except Exception:  # pragma: no cover - python-dotenv is a backend dependency
    pass

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("worker")

NOT_SUPERVISED = "This script must be started by workflow_worker.py"
NO_CREDENTIALS = "Google credentials are not available"


def _is_activity_fn(obj: Any) -> bool:
    if not callable(obj) or isinstance(obj, type):
        return False
    try:
        from temporalio import activity

        return activity._Definition.from_callable(obj) is not None  # type: ignore[attr-defined]
    except Exception:
        return hasattr(obj, "__temporal_activity_definition")


def _activity_name(fn: Any) -> str:
    defn = getattr(fn, "__temporal_activity_definition", None)
    return getattr(defn, "name", None) or getattr(fn, "__name__", repr(fn))


def _assigned_files(directory: Path) -> List[Path]:
    raw = os.environ.get("WORKER_WORKFLOW_FILES")
    every = sorted(directory.glob("workflow_*.py"))
    if not raw:
        return every
    try:
        names = json.loads(raw)
        if not isinstance(names, list):
            raise ValueError("not a list")
    except ValueError as exc:
        logger.error("WORKER_WORKFLOW_FILES is not a JSON list (%s); loading every workflow file", exc)
        return every
    wanted = {Path(str(n)).name for n in names}
    return [f for f in every if f.name in wanted]


def discover_workflows_and_activities(directory: Path) -> Tuple[List[Any], List[Any]]:
    directory = Path(directory).resolve()
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
    workflows: Dict[str, Any] = {}
    activities: Dict[str, Any] = {}
    for f in _assigned_files(directory):
        try:
            sys.modules.pop(f.stem, None)
            mod = importlib.import_module(f.stem)
        except Exception:
            logger.exception("could not import %s; its workflow will not run", f.name)
            continue
        for obj in vars(mod).values():
            if isinstance(obj, type) and hasattr(obj, "__temporal_workflow_definition"):
                name = getattr(getattr(obj, "__temporal_workflow_definition"), "name", obj.__name__)
                workflows.setdefault(name, obj)
            elif _is_activity_fn(obj):
                activities.setdefault(_activity_name(obj), obj)
    return list(workflows.values()), list(activities.values())


def _setup_observability() -> None:
    try:
        from app import observability  # type: ignore

        observability.setup("worker")
    except Exception as exc:
        logger.debug("observability not set up: %s", exc)


def _flush_observability() -> None:
    try:
        from app import observability  # type: ignore

        flush = getattr(observability, "flush", None) or getattr(observability, "shutdown", None)
        if callable(flush):
            flush()
    except Exception:
        pass


def _init_credentials(ws: str) -> None:
    from app.dependencies import init_provider

    init_provider()
    if ws:
        from app.providers.context import context_for_workspace

        context_for_workspace(ws)


async def _run_worker(workflows: List[Any], activities: List[Any]) -> None:
    from temporalio.worker import Worker

    from app.config import settings
    from app.providers.temporal import client as tclient

    queue = os.environ.get("DEPLOYMENT_NAME") or "default"
    client = await tclient.get_client()
    threads = int(os.environ.get("WORKER_THREADS") or getattr(settings, "WORKER_THREADS", 0) or 16)
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=threads, thread_name_prefix="activity")
    worker = Worker(
        client,
        task_queue=queue,
        workflows=workflows,
        activities=activities,
        activity_executor=executor,
        max_concurrent_activities=int(getattr(settings, "WORKER_MAX_ACTIVITIES", 20) or 20),
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):  # Windows
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    logger.info("Starting Temporal worker task_queue=%s", queue)
    runner = asyncio.create_task(worker.run())
    waiter = asyncio.create_task(stop.wait())
    done, _ = await asyncio.wait({runner, waiter}, return_when=asyncio.FIRST_COMPLETED)
    if runner in done:
        runner.result()  # a crash propagates
        return
    logger.info("Stopping Temporal worker task_queue=%s", queue)
    await worker.shutdown()
    executor.shutdown(wait=False, cancel_futures=True)


def run() -> int:
    directory = os.environ.get("WORKFLOWS_DIR")
    if not directory:
        print(NOT_SUPERVISED, file=sys.stderr)
        return 1
    ws = os.environ.get("APP_WORKSPACE_ID") or ""
    queue = os.environ.get("DEPLOYMENT_NAME") or "default"
    logger.info("Workflow worker for workspace %s on queue %s (workflows in %s)", ws or "default", queue, directory)
    _setup_observability()
    try:
        _init_credentials(ws)
    except Exception as exc:
        logger.error("%s: %s", NO_CREDENTIALS, exc)
        print(NO_CREDENTIALS, file=sys.stderr)
        return 1
    from app.auth.context import set_process_workspace
    from app.db_setup import prepare_database

    prepare_database(seed_rules=True)
    set_process_workspace(ws or None)
    workflows, activities = discover_workflows_and_activities(Path(directory))
    logger.info("Loaded %d workflow(s) and %d activit(ies)", len(workflows), len(activities))
    if not activities:
        logger.warning("No activities were found in %s; executions will stall", directory)
    try:
        asyncio.run(_run_worker(workflows, activities))
    except Exception:
        logger.exception("Temporal worker crashed")
        _flush_observability()
        return 1
    _flush_observability()
    return 0


if __name__ == "__main__":
    sys.exit(run())
