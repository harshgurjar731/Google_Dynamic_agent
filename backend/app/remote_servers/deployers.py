"""Deploys to remote servers.

- pushes a dynamic tool's code to a tool endpoint (synchronous);
- deploys a workflow package over SSH or HTTP as a background task;
- provisions Brev instances;
- runs console commands with streaming output and cancel;
- builds the compose and delete shell commands;
- inspects deployed workflows and their ``.env`` identity;
- fails deployments that a backend restart interrupted.

Secrets never land in the deployment row: ``.env`` values are stored by name only,
the SQL database by mode only, the service-account key as a boolean. ``.env`` is
read and written over exec channels (Brev's gateway drops SFTP sessions now and
then); the package itself still goes over SFTP. Background failures are recorded on
the row, never raised; the final status write retries through SQLite lock
contention, because a lost write would leave a row "running" forever.
"""
from __future__ import annotations

import asyncio
import base64
import difflib
import hashlib
import io
import json
import logging
import re
import shlex
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import httpx

from app.remote_servers import providers, store
from app.remote_servers import secrets as secret_box
from app.remote_servers.edge import EDGE_BLOCK_ADVICE, edge_block

logger = logging.getLogger(__name__)

_TASKS: Set[asyncio.Task] = set()
_CANCEL: Dict[int, threading.Event] = {}
_DB_LOCK = threading.Lock()

_WORKFLOW_DIR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MAX_COMMAND_LOG = 1_000_000
ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*\x07|[@-Z\\-_])")
_PLAIN_OUTPUT = "env COMPOSE_PROGRESS=plain BUILDKIT_PROGRESS=plain COMPOSE_ANSI=never NO_COLOR=1 DEBIAN_FRONTEND=noninteractive"
_DC = 'if docker compose version >/dev/null 2>&1; then DC="docker compose"; else DC="docker-compose"; fi'
_COMPOSE_FILE = "docker-compose.deploy.yml"
BUILD_SERVICES = ("backend",)

_WORKER_READY = "Starting Temporal worker"
_WORKER_FAILURES = ("Bootstrap failed:", "Inner worker crashed", "Google credentials are not available",
                    "Traceback (most recent call last)")
_WAIT_SECONDS = 180
_WAIT_POLL = 5


class DeployError(RuntimeError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _error_text(exc: BaseException) -> str:
    text = str(exc).strip()
    return text or f"{type(exc).__name__} (no details — see the backend log)"


def _spawn(coro) -> asyncio.Task:
    task = asyncio.get_running_loop().create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _model():
    from app.remote_server_model import RemoteDeployment, RemoteServer

    return RemoteServer, RemoteDeployment


# --------------------------------------------------------------------------- log
class _DeployLog:
    """Buffered deployment log, flushed to the row at most once a second."""

    def __init__(self, dep_id: int) -> None:
        self.dep_id = dep_id
        self._buf: List[str] = []
        self._lock = threading.Lock()
        self._last = 0.0
        self._timer: Optional[threading.Timer] = None

    def write(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self._buf.append(text)
            due = time.monotonic() - self._last >= 1.0
            if not due and self._timer is None:
                self._timer = threading.Timer(1.0, self._timer_flush)
                self._timer.daemon = True
                self._timer.start()
        if due:
            self.flush()

    def _timer_flush(self) -> None:
        with self._lock:
            self._timer = None
        self.flush()

    def step(self, text: str) -> None:
        self.write(f"\n▶ {text}\n")
        self.flush()

    def line(self, text: str) -> None:
        self.write(text.rstrip("\n") + "\n")

    def flush(self, **fields: Any) -> None:
        from sqlalchemy.exc import OperationalError

        with self._lock:
            chunk = "".join(self._buf)
            self._buf.clear()
            self._last = time.monotonic()
        if not chunk and not fields:
            return
        _, RemoteDeployment = _model()
        with _DB_LOCK:
            for attempt in range(1, 6):
                db = _session()
                try:
                    dep = db.get(RemoteDeployment, self.dep_id)
                    if dep is None:
                        return
                    if chunk:
                        dep.log = (dep.log or "") + chunk
                    for key, value in fields.items():
                        setattr(dep, key, value)
                    db.commit()
                    return
                except OperationalError:
                    db.rollback()
                    if attempt == 5:
                        logger.exception("Could not write deployment %s", self.dep_id)
                        return
                    time.sleep(0.5 * attempt)
                finally:
                    db.close()


# --------------------------------------------------------------------------- env helpers
def clean_env(values: Optional[Dict[str, Any]], what: str = "environment variable") -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key, value in (values or {}).items():
        key = str(key).strip()
        if value is None or str(value).strip() == "":
            continue
        if not _ENV_NAME.match(key):
            raise DeployError(f"Invalid {what} name '{key}'")
        text = str(value)
        if "\n" in text or "\r" in text:
            raise DeployError(f"The {what} '{key}' must be a single line")
        out[key] = text
    return out


def _env_keys(text: str) -> List[str]:
    return list(store.parse_env_lines(text).keys())


def _merge_env(text: str, overrides: Dict[str, str]) -> str:
    """Replace keys in place; append new ones under a marker comment."""
    if not overrides:
        return text
    lines = (text or "").splitlines()
    seen: Set[str] = set()
    for i, raw in enumerate(lines):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key = stripped.split("=", 1)[0].strip()
        if key in overrides:
            lines[i] = f"{key}={overrides[key]}"
            seen.add(key)
    new = [k for k in overrides if k not in seen]
    if new:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("# Added by remote deployment")
        lines += [f"{k}={overrides[k]}" for k in new]
    return "\n".join(lines) + "\n"


def _missing_env(current: str, template: str) -> List[Tuple[str, str]]:
    have = set(_env_keys(current))
    return [(k, v) for k, v in store.parse_env_lines(template).items() if k not in have]


def _env_typo_warnings(keys: List[str], known: List[str]) -> List[str]:
    warnings: List[str] = []
    known_set = set(known)
    for key in keys:
        if key in known_set:
            continue
        close = difflib.get_close_matches(key, known, n=1, cutoff=0.85)
        if close:
            warnings.append(f"⚠ {key} is not in .env — did you mean {close[0]}? It is added as a new key.")
    return warnings


def _merge_remote_env(server_env: Dict[str, str], form_env: Dict[str, str]) -> Dict[str, str]:
    return {**server_env, **form_env}


def _sa_client_email(b64: str) -> Optional[str]:
    try:
        data = json.loads(base64.b64decode(b64.strip().strip("'\"")).decode("utf-8"))
        return data.get("client_email")
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------- remote files
def _read_remote_file(client: Any, path: str) -> Optional[str]:
    from app.remote_servers import ssh

    code, out = ssh.run(client, f"if [ -f {path} ]; then cat {path}; else exit 3; fi", timeout=60)
    if code == 3:
        return None
    if code != 0:
        raise DeployError(f"Could not read {path} (exit {code})")
    return out


def _write_remote_file(client: Any, path: str, content: str) -> None:
    from app.remote_servers import ssh

    tmp = f"{path}.tmp.$$"
    cmd = f"umask 077 && cat > {tmp} && chmod 600 {tmp} && mv -f {tmp} {path}"
    code, out = ssh.run(client, cmd, timeout=60, stdin=content)
    if code != 0:
        raise DeployError(f"Could not write {path} (exit {code}): {out.strip()[:300]}")


# --------------------------------------------------------------------------- compose commands
def build_compose_command(services: Optional[List[str]] = None, no_cache: bool = False, pull: bool = False,
                          run_bootstrap: bool = False, start: bool = True, force_recreate: bool = False,
                          remove_orphans: bool = False, build_args: Optional[Dict[str, str]] = None) -> str:
    svc = " ".join(shlex.quote(s) for s in (services or list(BUILD_SERVICES)))
    steps = [_DC]
    build = f"$DC -f {_COMPOSE_FILE} build"
    if no_cache:
        build += " --no-cache"
    if pull:
        build += " --pull"
    for key, value in (build_args or {}).items():
        build += " --build-arg " + shlex.quote(f"{key}={value}")
    steps.append(f"{build} {svc}")
    if run_bootstrap:
        steps.append(f"$DC -f {_COMPOSE_FILE} run --rm backend python bootstrap_deploy.py")
    if start:
        up = f"$DC -f {_COMPOSE_FILE} up -d"
        if force_recreate:
            up += " --force-recreate"
        if remove_orphans:
            up += " --remove-orphans"
        steps.append(f"{up} {svc}")
        steps.append(f"$DC -f {_COMPOSE_FILE} ps")
    return steps[0] + "; " + " && ".join(steps[1:])


def build_delete_command(workflow: str, stop_containers: bool = True, remove_volumes: bool = False,
                         remove_images: bool = False) -> str:
    if not _WORKFLOW_DIR.match(workflow or ""):
        raise DeployError(f"Invalid workflow directory '{workflow}'")
    d = shlex.quote(workflow)
    parts = [f"if [ ! -f {d}/manifest.json ]; then echo 'No deployed workflow named {workflow} here'; exit 1; fi"]
    if stop_containers:
        down = f"$DC -f {_COMPOSE_FILE} --profile tools --profile knowledge-graph down --remove-orphans"
        if remove_volumes:
            down += " -v"
        if remove_images:
            down += " --rmi local"
        parts.append(
            f"( cd {d} && {_DC}; [ -f .env ] || : > .env; if [ -f {_COMPOSE_FILE} ]; then {down}; fi ) "
            "|| { echo 'Stopping the containers failed — the files were kept'; exit 1; }")
    parts.append(f"rm -rf {d} 2>/dev/null || sudo -n rm -rf {d} 2>/dev/null || true")
    parts.append(f"if [ -e {d} ]; then echo 'Some files could not be removed (owned by another user):'; "
                 f"find {d} ! -user \"$(id -un)\" -print 2>/dev/null | head -20; exit 1; fi")
    parts.append(f"echo 'Deleted {workflow}'")
    return "\n".join(parts)


# --------------------------------------------------------------------------- tools
async def send_tool(db: Any, server: Any, tool_id: str) -> Dict[str, Any]:
    from app.services import tool_resolver

    _, RemoteDeployment = _model()
    tools = await tool_resolver.list_tools()
    tool = next((t for t in tools if str(t.get("id")) == str(tool_id) or t.get("name") == tool_id), None)
    if tool is None:
        raise DeployError(f"Tool '{tool_id}' not found")
    code = tool.get("source_code") or ""
    if not code:
        raise DeployError(f"Tool '{tool.get('name')}' has no source code to send")
    name = tool.get("name") or str(tool_id)
    schema = tool.get("schema") or tool.get("parameters") or {}
    description = tool.get("description") or (schema.get("description") if isinstance(schema, dict) else None) \
        or f"Dynamic tool: {name}"
    payload = {"name": name, "description": description, "code": code}

    config = store.server_config(server)
    secrets = store.server_secrets(server)
    url = str(config.get("url") or server.url)
    dep = RemoteDeployment(server_id=server.id, kind="tool", target=name, status="running",
                           workspace_id=getattr(server, "workspace_id", None))
    db.add(dep)
    db.commit()
    db.refresh(dep)

    from app.remote_servers.checks import _verify_tls, http_auth

    headers, basic = http_auth(config, secrets)
    result: Dict[str, Any]
    try:
        async with httpx.AsyncClient(timeout=30, verify=_verify_tls(config)) as client:
            resp = await client.post(url, json=payload, headers=headers, auth=basic)
    except httpx.HTTPError as exc:
        result = {"status": "error", "error": f"Cannot reach remote server at {url}: {_error_text(exc)}"}
    else:
        blocked = edge_block(resp)
        if blocked:
            result = {"status": "error", "error": f"{blocked}. {EDGE_BLOCK_ADVICE}"}
        elif resp.status_code >= 400:
            result = {"status": "error", "error": f"Remote server returned {resp.status_code}: {resp.text[:500]}"}
        else:
            try:
                body = resp.json()
            except ValueError:
                body = resp.text[:500]
            result = {"status": "sent", "tool": name, "response": body}
    dep.status = "succeeded" if result["status"] == "sent" else "failed"
    dep.error = result.get("error")
    dep.log = json.dumps({k: v for k, v in result.items() if k != "response"})
    dep.finished_at = _now()
    db.commit()
    result["deployment_id"] = dep.id
    return result


# --------------------------------------------------------------------------- workflow deploy
def _in_flight(db: Any, server_id: int, kind: str, target: Optional[str] = None) -> Optional[Any]:
    _, RemoteDeployment = _model()
    q = db.query(RemoteDeployment).filter(RemoteDeployment.server_id == server_id, RemoteDeployment.kind == kind,
                                          RemoteDeployment.status.in_(["queued", "running"]))
    if target is not None:
        q = q.filter(RemoteDeployment.target == target)
    return q.first()


def start_workflow_deployment(db: Any, server: Any, workflow_name: str, options: Optional[Dict[str, Any]] = None) -> Any:
    from app.services.workflow_engine.models import DeploymentSqlSetup

    _, RemoteDeployment = _model()
    options = dict(options or {})
    existing = _in_flight(db, server.id, "workflow", workflow_name)
    if existing is not None:
        raise DeployError(f"'{workflow_name}' is already being deployed to this server (deployment #{existing.id})")
    action = options.get("action") or "full"
    if action not in {a["id"] for a in providers.WORKFLOW_ACTIONS}:
        raise DeployError(f"Unknown action '{action}'")
    env = clean_env(options.get("env"))
    sql = None
    if options.get("sql"):
        try:
            sql = DeploymentSqlSetup.model_validate(options["sql"])
        except Exception as exc:  # noqa: BLE001 - pydantic ValidationError
            raise DeployError(f"Invalid SQL database settings: {exc}") from exc
    sa_key = (options.get("service_account_key") or "").strip()
    temporal = clean_env({k: options.get(k) for k in ("TEMPORAL_ADDRESS", "TEMPORAL_NAMESPACE", "TEMPORAL_TLS_CERT",
                                                        "TEMPORAL_TLS_KEY", "TEMPORAL_TLS_CA", "GOOGLE_CLOUD_PROJECT",
                                                        "DEPLOYMENT_NAME")}, "setting")
    safe = {
        "action": action,
        "custom_command": options.get("custom_command") or None,
        "api_key_provided": bool(sa_key),
        "env_keys": sorted(env.keys()),
        "no_cache": bool(options.get("no_cache")),
        "sql_mode": sql.mode if sql else None,
        "sql_seeded": bool(sql and getattr(sql, "seed_sql", None)),
    }
    dep = RemoteDeployment(server_id=server.id, kind="workflow", target=workflow_name, status="queued",
                           options=json.dumps(safe), log="", workspace_id=getattr(server, "workspace_id", None))
    db.add(dep)
    db.commit()
    db.refresh(dep)
    private = {"env": env, "sql": sql, "service_account_key": sa_key, "settings": temporal,
               "custom_command": options.get("custom_command"), "no_cache": bool(options.get("no_cache")), "action": action}
    _spawn(_run_workflow_deployment(dep.id, server.id, workflow_name, private))
    return dep


async def _build_package(workflow_name: str, setup: Any) -> Tuple[Any, Any, bytes, Any]:
    from app.dependencies import get_ai_client
    from app.services import workflow_packager
    from app.services.workflow_engine import engine as workflow_engine

    workflow = await asyncio.to_thread(workflow_engine.get_workflow, workflow_name)
    if workflow is None:
        raise DeployError(f"Workflow '{workflow_name}' not found")
    try:
        client = get_ai_client()
        manifest = await asyncio.to_thread(workflow_packager.build_deployment_manifest, workflow, client)
        data = await asyncio.to_thread(workflow_packager.build_package_zip, workflow, manifest, setup)
        sql = workflow_packager._sql_setup(manifest, setup)
    except workflow_packager.PackagingError as exc:
        raise DeployError(str(exc)) from exc
    return workflow, manifest, data, sql


async def _maybe_await(value: Any) -> Any:
    if asyncio.iscoroutine(value):
        return await value
    return value


def _load_server(server_id: int) -> Tuple[Any, Dict[str, Any], Dict[str, Any]]:
    RemoteServer, _ = _model()
    db = _session()
    try:
        server = db.get(RemoteServer, server_id)
        if server is None:
            raise DeployError("The server was deleted")
        db.expunge(server)
        return server, store.server_config(server), store.server_secrets(server)
    finally:
        db.close()


async def _run_workflow_deployment(dep_id: int, server_id: int, workflow_name: str, private: Dict[str, Any]) -> None:
    from app.services.workflow_engine.models import DeploymentSetup

    log = _DeployLog(dep_id)
    log.flush(status="running")
    try:
        server, config, secrets = _load_server(server_id)
        p = providers.get_provider(server.provider) or {}
        if p.get("provisioned") and not config.get("host"):
            raise DeployError("This server has not been provisioned yet — provision it first")
        log.step(f"Packaging workflow '{workflow_name}'")
        setup = DeploymentSetup(sql=private.get("sql")) if private.get("sql") else None
        workflow, manifest, data, sql = await _build_package(workflow_name, setup)
        log.line(f"Package: {len(data) / 1024:.0f} KiB — {len(manifest.agents)} agent(s), "
                 f"{len(manifest.dynamic_tools)} dynamic tool(s), {len(manifest.connectors)} connector(s)")
        if manifest.uses_knowledge_graph:
            log.line("The workflow uses the knowledge graph: Neo4j is included (compose profile knowledge-graph).")
        if sql is not None:
            log.line(f"SQL tools: database mode '{sql.mode}'.")

        overrides = store.parse_env_lines(secrets.get("env_vars"))
        overrides.update(private.get("env") or {})
        if sql is not None and sql.mode == "external" and sql.url:
            overrides["SQL_TOOLS_DATABASE_URL"] = sql.url
        if private.get("service_account_key"):
            from app.services.workflow_packager import encode_service_account

            try:
                overrides["GOOGLE_SA_JSON_B64"] = encode_service_account(private["service_account_key"])
            except Exception as exc:  # noqa: BLE001
                raise DeployError(f"The service-account key is not valid JSON: {_error_text(exc)}") from exc
        overrides.update(private.get("settings") or {})

        if p.get("transport") == "ssh":
            await asyncio.to_thread(_deploy_over_ssh, log, server, config, secrets, workflow_name, data,
                                    overrides, private)
        else:
            await _deploy_over_http(log, config, secrets, workflow_name, data, manifest, overrides)

        needs_auth = [c for c in manifest.connectors if (c.auth or "none") != "none"]
        if needs_auth:
            names = ", ".join(sorted({c.connector_name for c in needs_auth}))
            log.line(f"⚠ Authorise these connectors in the target workspace before running: {names}")
        log.step("Done")
        log.flush(status="succeeded", finished_at=_now())
    except Exception as exc:  # noqa: BLE001 - recorded on the row
        if not isinstance(exc, (DeployError,)) and type(exc).__name__ not in ("SSHError", "BrevError"):
            logger.exception("Workflow deployment %s failed", dep_id)
        msg = _error_text(exc)
        log.line(f"✖ {msg}")
        log.flush(status="failed", error=msg, finished_at=_now())


def _check_worker_env(log: _DeployLog, env_text: str) -> None:
    values = store.parse_env_lines(env_text)
    sa = (values.get("GOOGLE_SA_JSON_B64") or "").strip().strip("'\"")
    adc = (values.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if not (sa or adc) or not (values.get("DEPLOYMENT_NAME") or "").strip():
        raise DeployError("Google credentials and DEPLOYMENT_NAME are required")
    if sa:
        remote_email = _sa_client_email(sa)
        try:
            from app.dependencies import PLATFORM, current_workspace_credential

            cred = current_workspace_credential()
            local_email = None if cred == PLATFORM else json.loads(cred).get("client_email")
        except Exception:  # noqa: BLE001
            local_email = None
        if remote_email and local_email and remote_email != local_email:
            log.line(f"⚠ The server's service account ({remote_email}) is not this workspace's key ({local_email}).")
    try:
        from app.auth.workers import current_deployment_name
        from app.config import settings

        if settings.WORKFLOW_WORKER_ENABLED and values.get("DEPLOYMENT_NAME") == current_deployment_name():
            log.line(f"⚠ This app's own worker also polls the task queue '{values.get('DEPLOYMENT_NAME')}' — "
                     "runs will be shared between the two workers.")
    except Exception:  # noqa: BLE001
        pass


def _start_worker_command(no_cache: bool) -> str:
    return build_compose_command(["backend"], no_cache=no_cache, start=True, force_recreate=True, remove_orphans=True)


def _wait_for_worker(client: Any, log: _DeployLog, workdir: str) -> None:
    from app.remote_servers import ssh

    log.step(f"Waiting up to {_WAIT_SECONDS}s for the worker to poll Temporal")
    cmd = f"{_DC}; $DC -f {_COMPOSE_FILE} logs --tail 400 backend"
    deadline = time.monotonic() + _WAIT_SECONDS
    while time.monotonic() < deadline:
        _, out = ssh.run(client, f"cd {workdir} && {_PLAIN_OUTPUT} bash -lc {shlex.quote(cmd)}", timeout=60)
        out = ANSI_ESCAPE.sub("", out)
        for marker in _WORKER_FAILURES:
            if marker in out:
                tail = "\n".join(out.strip().splitlines()[-40:])
                log.line(tail)
                raise DeployError(f"The worker failed to start ({marker.rstrip(':')}) — see the log above")
        if _WORKER_READY in out:
            m = re.search(r"task_queue=(\S+)", out)
            log.line(f"✔ Worker is polling task queue {m.group(1) if m else '(unknown)'}")
            return
        time.sleep(_WAIT_POLL)
    log.line(f"⚠ The worker did not report '{_WORKER_READY}' within {_WAIT_SECONDS}s — check its logs.")


def _deploy_over_ssh(log: _DeployLog, server: Any, config: Dict[str, Any], secrets: Dict[str, Any],
                     workflow_name: str, data: bytes, overrides: Dict[str, str], private: Dict[str, Any]) -> None:
    from app.remote_servers import ssh

    log.step(f"Connecting to {store.display_address(server.provider, config)}")
    client = ssh.connect(config, secrets, expected_fingerprint=config.get("host_fingerprint") or None)
    try:
        base = ssh.shell_path(str(config.get("deploy_path") or "~/workflow-deployments"))
        code, out = ssh.run(client, f"mkdir -p {base} && cd {base} && pwd", timeout=60)
        if code != 0:
            raise DeployError(f"Cannot create the deploy path: {out.strip()[:300]}")
        root = out.strip().splitlines()[-1]
        workdir = shlex.quote(f"{root}/{workflow_name}")
        ssh.run(client, f"mkdir -p {workdir}", timeout=60)

        log.step("Uploading package.zip")
        sftp = client.open_sftp()
        try:
            sftp.putfo(io.BytesIO(data), f"{root}/{workflow_name}/package.zip")
        finally:
            sftp.close()

        log.step("Extracting")
        extract = (f"cd {workdir} && rm -rf backend/app/bundled_tools generated_workflows && "
                   "(python3 -m zipfile -e package.zip . 2>/dev/null || unzip -o -q package.zip) && rm -f package.zip")
        code, out = ssh.run(client, extract, timeout=300, on_output=log.write)
        if code != 0:
            raise DeployError(f"Extracting the package exited with status {code}")

        log.step("Writing .env")
        env_path = f"{workdir}/.env"
        current = _read_remote_file(client, env_path)
        template = _read_remote_file(client, f"{workdir}/.env.template")
        if current is not None:
            missing = _missing_env(current, template or "")
            if missing:
                current = current.rstrip("\n") + "\n\n# Added from .env.template\n" + \
                    "".join(f"{k}={v}\n" for k, v in missing)
                log.line(f"Kept the existing .env; added {len(missing)} new key(s): {', '.join(k for k, _ in missing)}")
            else:
                log.line("Kept the existing .env")
        elif template is not None:
            current = template
            log.line("Created .env from .env.template")
        else:
            raise DeployError("The package has neither .env nor .env.template")
        for warning in _env_typo_warnings(list(overrides.keys()), _env_keys(current)):
            log.line(warning)
        merged = _merge_env(current, overrides)
        if overrides:
            log.line(f"Applied {len(overrides)} override(s): {', '.join(sorted(overrides))}")
        _write_remote_file(client, env_path, merged)

        action = private.get("action") or "full"
        label, command, timeout, wait = None, None, 0, False
        if action == "full":
            _check_worker_env(log, merged)
            label, command, timeout, wait = "Start worker", _start_worker_command(bool(private.get("no_cache"))), 3600, True
        elif action == "bootstrap":
            label, command, timeout = "Bootstrap", providers.BOOTSTRAP_COMMAND, 900
        elif action == "bootstrap_compose":
            label, command, timeout = "Start worker", _start_worker_command(bool(private.get("no_cache"))), 3600
        elif action == "custom":
            command = private.get("custom_command") or config.get("post_deploy_command")
            if not command:
                raise DeployError("No custom command given and the server has no default command")
            label, timeout = "Custom command", 1800
        if command:
            log.step(label)
            full = f"cd {workdir} && {_PLAIN_OUTPUT} bash -lc {shlex.quote(command)}"
            code, _ = ssh.run(client, full, timeout=timeout, on_output=lambda t: log.write(ANSI_ESCAPE.sub("", t).replace("\r", "")))
            if code != 0:
                raise DeployError(f"{label} exited with status {code}")
            if wait:
                _wait_for_worker(client, log, workdir)
    finally:
        client.close()


async def _deploy_over_http(log: _DeployLog, config: Dict[str, Any], secrets: Dict[str, Any], workflow_name: str,
                            data: bytes, manifest: Any, overrides: Dict[str, str]) -> None:
    from app.remote_servers.checks import _verify_tls, http_auth

    url = str(config.get("url") or "")
    log.step(f"Uploading to {url}")
    headers, basic = http_auth(config, secrets)
    files = {"file": (f"workflow_{workflow_name}_deploy.zip", data, "application/zip")}
    form = {"workflow_name": workflow_name, "manifest": manifest.model_dump_json(), "env": json.dumps(overrides)}
    try:
        async with httpx.AsyncClient(timeout=300, verify=_verify_tls(config)) as client:
            resp = await client.post(url, files=files, data=form, headers=headers, auth=basic)
    except httpx.HTTPError as exc:
        raise DeployError(f"Cannot reach remote server at {url}: {_error_text(exc)}") from exc
    blocked = edge_block(resp)
    if blocked:
        raise DeployError(f"{blocked}. {EDGE_BLOCK_ADVICE}")
    if resp.status_code >= 400:
        raise DeployError(f"Remote server returned {resp.status_code}: {resp.text[:500]}")
    log.line(f"Remote server answered HTTP {resp.status_code}: {resp.text[:1000]}")


# --------------------------------------------------------------------------- Brev
def start_brev_provision(db: Any, server: Any, options: Optional[Dict[str, Any]] = None) -> Any:
    _, RemoteDeployment = _model()
    existing = _in_flight(db, server.id, "provision")
    if existing is not None:
        raise DeployError(f"This server is already being provisioned (deployment #{existing.id})")
    config = store.server_config(server)
    if not config.get("instance_name"):
        raise DeployError("Instance name is required")
    dep = RemoteDeployment(server_id=server.id, kind="provision", target=config["instance_name"], status="queued",
                           options=json.dumps({}), log="", workspace_id=getattr(server, "workspace_id", None))
    db.add(dep)
    db.commit()
    db.refresh(dep)
    _spawn(_run_brev_provision(dep.id, server.id))
    return dep


def _resolve_brev(log: _DeployLog, config: Dict[str, Any], secrets: Dict[str, Any]) -> Dict[str, Any]:
    from app.remote_servers import accounts, brev

    name = config["instance_name"]
    if secrets.get("brev_token"):
        log.step("Logging in to Brev with the server's token")
        brev.login(secrets["brev_token"])
    log.step(f"Checking that '{name}' is running")
    try:
        brev.require_running(name)
    except brev.BrevLoginRequired:
        token = accounts.remembered_token("brev")
        if not token:
            raise
        log.line("The Brev CLI was logged out — logging in again with the saved account token")
        brev.login(token)
        brev.require_running(name)
    log.step("Reading the SSH details")
    details = brev.ssh_details(name)
    public_host = config.get("public_host") or None
    public_port = config.get("public_port") or None
    if public_host or public_port:
        host = public_host or details["host"]
        port = brev.override_port(details, public_host, public_port)
    elif details.get("proxied"):
        raise DeployError(f"Brev reaches '{name}' through a proxy, which this backend cannot use. In the Brev console "
                          "open the instance's Access tab, expose port 22 (or a TCP port), and set it as the public "
                          "host and port under Edit.")
    else:
        host, port = details["host"], details["port"]
    try:
        import ipaddress

        if ipaddress.ip_address(host) in ipaddress.ip_network("100.64.0.0/10"):
            log.line(f"⚠ {host} is a Brev overlay (100.64/10) address — reachable only from inside Brev's network.")
    except ValueError:
        pass
    return {"host": host, "port": int(port), "username": details.get("username") or "ubuntu",
            "brev_env": details.get("brev_env"), "brev_port_id": details.get("brev_port_id"),
            "brev_linux_user": details.get("brev_linux_user"), "private_key": details.get("private_key")}


def _prepare_brev_vm(log: _DeployLog, config: Dict[str, Any], secrets: Dict[str, Any]) -> str:
    from app.remote_servers import brev, ssh

    log.step("Preparing the VM (python3, venv, unzip, Docker)")
    client = ssh.connect(config, secrets)
    try:
        code, _ = ssh.run(client, brev.PREP_SCRIPT, timeout=1200, on_output=log.write)
        if code != 0:
            raise DeployError(f"Preparing the VM exited with status {code}")
        return getattr(client, "host_fingerprint", "") or ""
    finally:
        client.close()


def _save_brev_connection(server_id: int, resolved: Dict[str, Any], fingerprint: Optional[str]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    RemoteServer, _ = _model()
    db = _session()
    try:
        server = db.get(RemoteServer, server_id)
        if server is None:
            raise DeployError("The server was deleted")
        cfg = store.server_config(server)
        for key in ("host", "port", "username", "brev_env", "brev_port_id", "brev_linux_user"):
            if resolved.get(key) is not None:
                cfg[key] = resolved[key]
        cfg.pop("host_fingerprint", None)
        if fingerprint:
            cfg["host_fingerprint"] = fingerprint
        sec = store.server_secrets(server)
        if resolved.get("private_key"):
            sec["private_key"] = resolved["private_key"]
        server.config = json.dumps(cfg)
        server.secrets = secret_box.encrypt(sec)
        server.url = store.display_address(server.provider, cfg)
        db.commit()
        return cfg, sec
    finally:
        db.close()


async def _run_brev_provision(dep_id: int, server_id: int) -> None:
    from app.remote_servers import checks

    log = _DeployLog(dep_id)
    log.flush(status="running")
    try:
        _, config, secrets = _load_server(server_id)
        resolved = await asyncio.to_thread(_resolve_brev, log, config, secrets)
        log.line(f"SSH: {resolved['username']}@{resolved['host']}:{resolved['port']}")
        config, secrets = await asyncio.to_thread(_save_brev_connection, server_id, resolved, None)
        fp = await asyncio.to_thread(_prepare_brev_vm, log, config, secrets)
        config, secrets = await asyncio.to_thread(_save_brev_connection, server_id, resolved, fp)
        log.step("Running diagnostics")
        result = await checks.run_checks("brev", config, secrets)
        _save_check(server_id, result)
        for c in result.get("checks", []):
            if c["status"] in ("warn", "fail"):
                log.line(f"{'⚠' if c['status'] == 'warn' else '✖'} {c['label']}: {c['detail']}")
        if result.get("status") == "unreachable":
            raise DeployError("Provisioned, but the diagnostics cannot reach the VM")
        log.step(f"Provisioned — status {result.get('status')}")
        log.flush(status="succeeded", finished_at=_now())
    except Exception as exc:  # noqa: BLE001
        if not isinstance(exc, DeployError) and type(exc).__name__ not in ("SSHError", "BrevError", "BrevLoginRequired"):
            logger.exception("Brev provisioning %s failed", dep_id)
        msg = _error_text(exc)
        log.line(f"✖ {msg}")
        log.flush(status="failed", error=msg, finished_at=_now())


def _save_check(server_id: int, result: Dict[str, Any]) -> None:
    RemoteServer, _ = _model()
    db = _session()
    try:
        server = db.get(RemoteServer, server_id)
        if server is None:
            return
        server.last_status = result.get("status")
        server.last_check = json.dumps(result)
        server.last_checked_at = _now()
        db.commit()
    finally:
        db.close()


# --------------------------------------------------------------------------- console
def start_remote_command(db: Any, server: Any, command: Optional[str] = None, preset: Optional[str] = None,
                         workflow: Optional[str] = None, timeout: Optional[int] = None, action: Optional[str] = None,
                         env: Optional[Dict[str, Any]] = None, target: Optional[str] = None) -> Any:
    _, RemoteDeployment = _model()
    long_running = False
    if preset:
        found = next((p for p in providers.COMMAND_PRESETS if p["id"] == preset), None)
        if found is None:
            raise DeployError(f"Unknown preset '{preset}'")
        if found.get("scope") == "workflow" and not workflow:
            raise DeployError(f"'{found['label']}' runs in a workflow's folder — choose a workflow")
        command = found["command"]
        long_running = bool(found.get("long_running"))
    command = (command or "").strip()
    if not command:
        raise DeployError("Enter a command")
    if workflow and not _WORKFLOW_DIR.match(workflow):
        raise DeployError(f"Invalid workflow directory '{workflow}'")
    t = int(timeout or (3600 if long_running else 300))
    if long_running:
        t = max(t, 3600)
    t = max(5, min(3600, t))
    clean = clean_env(env)
    opts = {"command": command, "preset": preset, "workflow": workflow, "timeout": t, "action": action,
            "env_keys": sorted(clean.keys())}
    dep = RemoteDeployment(server_id=server.id, kind="command", target=target or workflow or preset or "command",
                           status="queued", options=json.dumps(opts), log="",
                           workspace_id=getattr(server, "workspace_id", None))
    db.add(dep)
    db.commit()
    db.refresh(dep)
    _CANCEL[dep.id] = threading.Event()
    _spawn(_run_remote_command(dep.id, server.id, command, workflow, t, clean))
    return dep


def cancel_command(dep_id: int) -> bool:
    event = _CANCEL.get(dep_id)
    if event is None:
        return False
    event.set()
    return True


async def _run_remote_command(dep_id: int, server_id: int, command: str, workflow: Optional[str], timeout: int,
                              env: Dict[str, str]) -> None:
    log = _DeployLog(dep_id)
    log.flush(status="running")
    cancel = _CANCEL.get(dep_id) or threading.Event()
    try:
        server, config, secrets = _load_server(server_id)
        p = providers.get_provider(server.provider) or {}
        if p.get("transport") != "ssh":
            raise DeployError("Commands can only run on SSH servers")
        code = await asyncio.to_thread(_command_over_ssh, log, config, secrets, command, workflow, timeout, env, cancel)
        if code == 0:
            log.line("\n✔ exit 0")
            log.flush(status="succeeded", finished_at=_now())
        else:
            log.line(f"\n✖ exit {code}")
            log.flush(status="failed", error=f"Exited with status {code}", finished_at=_now())
    except Exception as exc:  # noqa: BLE001
        msg = _error_text(exc)
        if msg == "Stopped":
            log.line("\n■ Stopped")
            log.flush(status="failed", error="Stopped", finished_at=_now())
        else:
            if not isinstance(exc, DeployError) and type(exc).__name__ != "SSHError":
                logger.exception("Remote command %s failed", dep_id)
            log.line(f"\n✖ {msg}")
            log.flush(status="failed", error=msg, finished_at=_now())
    finally:
        _CANCEL.pop(dep_id, None)


def _command_over_ssh(log: _DeployLog, config: Dict[str, Any], secrets: Dict[str, Any], command: str,
                      workflow: Optional[str], timeout: int, env: Dict[str, str], cancel: threading.Event) -> int:
    from app.remote_servers import ssh

    client = ssh.connect(config, secrets, expected_fingerprint=config.get("host_fingerprint") or None)
    written = [0]
    truncated = [False]

    def out(text: str) -> None:
        if truncated[0]:
            return
        text = ANSI_ESCAPE.sub("", text).replace("\r", "")
        if written[0] + len(text) > _MAX_COMMAND_LOG:
            text = text[: max(0, _MAX_COMMAND_LOG - written[0])]
            truncated[0] = True
            log.write(text + f"\n… output truncated at {_MAX_COMMAND_LOG:,} characters\n")
            return
        written[0] += len(text)
        log.write(text)

    try:
        base = ssh.shell_path(str(config.get("deploy_path") or "~/workflow-deployments"))
        ssh.run(client, f"mkdir -p {base}", timeout=30)
        where = f"{base}/{shlex.quote(workflow)}" if workflow else base
        if env and workflow:
            env_path = f"{where}/.env"
            current = _read_remote_file(client, env_path) or ""
            _write_remote_file(client, env_path, _merge_env(current, env))
            log.line(f"Merged {len(env)} key(s) into .env: {', '.join(sorted(env))}")
        full = f"cd {where} && {_PLAIN_OUTPUT} bash -lc {shlex.quote(command)}"
        log.line(f"$ {command}")
        code, _ = ssh.run(client, full, timeout=timeout, on_output=out, cancel=cancel)
        return code
    finally:
        client.close()


# --------------------------------------------------------------------------- inspection
def remote_env_info(config: Dict[str, Any], secrets: Dict[str, Any], workflow: str) -> Dict[str, Any]:
    from app.remote_servers import ssh

    if not _WORKFLOW_DIR.match(workflow or ""):
        raise DeployError(f"Invalid workflow directory '{workflow}'")
    base = ssh.shell_path(str(config.get("deploy_path") or "~/workflow-deployments"))
    script = (
        f"cd {base}/{shlex.quote(workflow)} 2>/dev/null || {{ echo MISSING; exit 0; }}\n"
        "[ -f .env ] || { echo NOENV; exit 0; }\n"
        "val() { grep -E \"^$1=\" .env | tail -1 | cut -d= -f2- | tr -d \"\\r'\\\"\"; }\n"
        "echo \"DEPLOYMENT_NAME=$(val DEPLOYMENT_NAME)\"\n"
        "echo \"TEMPORAL_NAMESPACE=$(val TEMPORAL_NAMESPACE)\"\n"
        "sa=$(val GOOGLE_SA_JSON_B64)\n"
        "if [ -n \"$sa\" ]; then email=$(printf '%s' \"$sa\" | base64 -d 2>/dev/null | "
        "python3 -c 'import json,sys; print(json.load(sys.stdin).get(\"client_email\",\"\"))' 2>/dev/null); "
        "else email=''; fi\n"
        "if [ -n \"$email\" ]; then echo \"SA_EMAIL_SHA256=$(printf '%s' \"$email\" | sha256sum | cut -d' ' -f1)\"; "
        "else echo 'SA_EMAIL_SHA256='; fi\n"
    )
    client = ssh.connect(config, secrets, expected_fingerprint=config.get("host_fingerprint") or None)
    try:
        code, out = ssh.run(client, script, timeout=60)
    finally:
        client.close()
    text = out.strip()
    if text.startswith("MISSING"):
        raise DeployError(f"'{workflow}' is not deployed on this server")
    if text.startswith("NOENV"):
        raise DeployError(f"'{workflow}' has no .env on this server")
    values = store.parse_env_lines(text)
    return {"deployment_name": values.get("DEPLOYMENT_NAME") or None,
            "temporal_namespace": values.get("TEMPORAL_NAMESPACE") or None,
            "service_account_sha256": values.get("SA_EMAIL_SHA256") or None}


def service_account_fingerprint(key_json: str) -> Optional[str]:
    """SHA-256 of a key's ``client_email``, to compare with ``remote_env_info``."""
    try:
        email = json.loads(key_json).get("client_email")
    except (ValueError, AttributeError):
        return None
    return hashlib.sha256(email.encode()).hexdigest() if email else None


def list_remote_workflows(config: Dict[str, Any], secrets: Dict[str, Any]) -> List[Dict[str, Any]]:
    from app.remote_servers import ssh

    base = ssh.shell_path(str(config.get("deploy_path") or "~/workflow-deployments"))
    script = (
        f"cd {base} 2>/dev/null || exit 0\n"
        "for d in */; do d=${d%/}; [ -f \"$d/manifest.json\" ] || continue;\n"
        "  m=$(stat -c %Y \"$d/manifest.json\" 2>/dev/null || echo 0);\n"
        "  e=no; [ -f \"$d/.env\" ] && e=yes;\n"
        "  g=$(grep -o '\"generated_at\": *\"[^\"]*\"' \"$d/manifest.json\" | head -1 | sed 's/.*: *\"//; s/\"$//');\n"
        "  echo \"WF|$d|$m|$e|$g\"; done\n"
        "docker ps -a --format '{{.Label \"com.docker.compose.project\"}}|{{.Names}}|{{.State}}|{{.Status}}' 2>/dev/null "
        "| sed 's/^/CT|/' || true\n"
    )
    client = ssh.connect(config, secrets, expected_fingerprint=config.get("host_fingerprint") or None)
    try:
        _, out = ssh.run(client, script, timeout=60)
    finally:
        client.close()
    workflows: Dict[str, Dict[str, Any]] = {}
    containers: List[List[str]] = []
    for line in out.splitlines():
        parts = line.strip().split("|")
        if parts[0] == "WF" and len(parts) >= 5:
            try:
                mtime = datetime.fromtimestamp(int(parts[2]), tz=timezone.utc).isoformat()
            except ValueError:
                mtime = None
            workflows[parts[1]] = {"name": parts[1], "modified_at": mtime, "env": parts[3] == "yes",
                                   "generated_at": parts[4] or None, "containers": []}
        elif parts[0] == "CT" and len(parts) >= 5:
            containers.append(parts[1:])
    for project, name, state, status in containers:
        for wf_name, wf in workflows.items():
            if project and project == wf_name.lower():
                wf["containers"].append({"name": name, "state": state, "status": status})
    return sorted(workflows.values(), key=lambda w: w.get("modified_at") or "", reverse=True)


def recover_interrupted() -> int:
    _, RemoteDeployment = _model()
    db = _session()
    try:
        rows = db.query(RemoteDeployment).filter(RemoteDeployment.status.in_(["queued", "running"])).all()
        for dep in rows:
            dep.status = "failed"
            dep.error = "Interrupted: the backend restarted during this deployment"
            dep.finished_at = _now()
        db.commit()
        return len(rows)
    finally:
        db.close()
