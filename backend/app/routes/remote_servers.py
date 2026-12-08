"""Remote deployment targets: servers that receive tool code or workflow packages, the
provider catalog, provider accounts (Brev CLI login, cloud credentials), diagnostics,
tool push, workflow package deployment and deployment history. On SSH servers it can
also run console commands, build Docker stacks, delete deployed workflows and start
runs on the server's worker.

Long operations return a ``RemoteDeployment`` row; the UI polls
``GET /remote-servers/deployments/{id}``. Static paths are declared before
``/{server_id}`` so it does not capture them. Workspace scoping of the rows is applied
by the session (``auth/scoping.py``)."""
import asyncio
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.progress import tracker as progress
from app.remote_server_model import RemoteDeployment, RemoteServer
from app.remote_servers import accounts, checks, deployers, providers
from app.remote_servers import secrets as secret_box
from app.remote_servers import store
from app.remote_servers.accounts import AccountError
from app.remote_servers.deployers import DeployError
from app.remote_servers.store import ValidationError

router = APIRouter(prefix="/remote-servers", tags=["remote-servers"])


# --------------------------------------------------------------------------- bodies
class LoginBody(BaseModel):
    values: Dict[str, Any] = Field(default_factory=dict)
    remember: bool = False
    token: Optional[str] = None
    org: Optional[str] = None


class RefBody(BaseModel):
    ref: str


class OrgBody(BaseModel):
    org: str


class CommandBody(BaseModel):
    command: Optional[str] = None
    preset: Optional[str] = None
    workflow: Optional[str] = None
    timeout: int = 600


class BuildBody(BaseModel):
    workflow: str
    services: List[str] = Field(default_factory=lambda: ["backend"])
    no_cache: bool = False
    pull: bool = False
    run_bootstrap: bool = False
    start: bool = True
    force_recreate: bool = False
    remove_orphans: bool = False
    build_args: Dict[str, str] = Field(default_factory=dict)
    env: Dict[str, Any] = Field(default_factory=dict)


class DeleteWorkflowBody(BaseModel):
    workflow: str
    confirm: str = ""
    stop_containers: bool = True
    remove_volumes: bool = False
    remove_images: bool = False


class RunWorkflowBody(BaseModel):
    workflow: str
    input: Dict[str, Any] = Field(default_factory=dict)
    deployment_name: Optional[str] = None


class SendToolBody(BaseModel):
    tool_id: str


# --------------------------------------------------------------------------- helpers
def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _server(db: Session, server_id: int) -> RemoteServer:
    server = db.get(RemoteServer, server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="Remote server not found.")
    return server


def _require_ssh(server: RemoteServer) -> Dict[str, Any]:
    p = providers.get_provider(server.provider) or {}
    if p.get("transport") != "ssh":
        raise HTTPException(status_code=422, detail="This action needs an SSH server.")
    return p


def _parse_body(body: Dict[str, Any]) -> Dict[str, Any]:
    """The structured body, or the legacy ``{name, url, description}``."""
    provider_id = body.get("provider") or "mcp_code_endpoint"
    purpose = body.get("purpose") or ("tool" if provider_id == "mcp_code_endpoint" else "workflow")
    config = dict(body.get("config") or {})
    if body.get("url") and "url" not in config:
        config["url"] = body["url"]
    return {"name": (body.get("name") or "").strip(), "description": body.get("description") or "",
            "provider": provider_id, "purpose": purpose, "config": config, "secrets": body.get("secrets") or {},
            "initial_check": body.get("initial_check")}


def _save_check(db: Session, server: RemoteServer, result: Dict[str, Any]) -> None:
    db.refresh(server)  # a Brev check may have saved re-resolved settings from another session
    server.last_status = result.get("status")
    server.last_check = json.dumps(result, default=str)
    server.last_checked_at = _now()
    seen = result.get("host_fingerprint")
    if seen:
        cfg = store.server_config(server)
        if not cfg.get("host_fingerprint"):
            cfg["host_fingerprint"] = seen
            server.config = json.dumps(cfg)
    db.commit()


async def _check(server: RemoteServer) -> Dict[str, Any]:
    return await checks.run_checks(server.provider or "mcp_code_endpoint", store.server_config(server),
                                   store.server_secrets(server))


def _dep(dep: Any, include_log: bool = True) -> Dict[str, Any]:
    return store.deployment_to_dict(dep, include_log=include_log)


# --------------------------------------------------------------------------- static paths
@router.get("/providers")
def provider_catalog() -> Dict[str, Any]:
    return providers.catalog()


@router.get("/accounts")
async def account_list() -> Dict[str, Any]:
    ids = [p["id"] for p in accounts.account_providers()]
    states = await asyncio.gather(*[asyncio.to_thread(accounts.status, i) for i in ids], return_exceptions=True)
    out = []
    for pid, st in zip(ids, states):
        out.append(st if isinstance(st, dict) else {"provider": pid, "state": "error", "detail": str(st)})
    return {"accounts": out}


@router.get("/accounts/{provider}")
def account_status(provider: str) -> Dict[str, Any]:
    try:
        return accounts.status(provider)
    except AccountError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/accounts/{provider}/login")
def account_login(provider: str, body: LoginBody) -> Dict[str, Any]:
    values = dict(body.values)
    if body.token and "token" not in values:
        values["token"] = body.token
    if body.org and "org" not in values:
        values["org"] = body.org
    try:
        return accounts.login(provider, values, remember=body.remember)
    except AccountError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/accounts/{provider}/start")
def account_start(provider: str, body: RefBody) -> Dict[str, Any]:
    try:
        return accounts.start_instance(provider, body.ref)
    except AccountError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/accounts/{provider}/org")
def account_org(provider: str, body: OrgBody) -> Dict[str, Any]:
    try:
        return accounts.set_org(provider, body.org)
    except AccountError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/accounts/{provider}/logout")
def account_logout(provider: str) -> Dict[str, Any]:
    try:
        return accounts.logout(provider)
    except AccountError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("")
def list_servers(purpose: Optional[str] = None, db: Session = Depends(get_db)) -> Dict[str, Any]:
    q = db.query(RemoteServer)
    if purpose:
        q = q.filter(RemoteServer.purpose == purpose)
    rows = q.order_by(RemoteServer.created_at.desc(), RemoteServer.id.desc()).all()
    return {"servers": [store.to_dict(s) for s in rows]}


@router.post("", status_code=201)
def create_server(body: Dict[str, Any], db: Session = Depends(get_db)) -> Dict[str, Any]:
    data = _parse_body(body)
    if not data["name"]:
        raise HTTPException(status_code=422, detail="A name is required.")
    try:
        config, secrets = store.normalise(data["provider"], data["purpose"], data["config"], data["secrets"])
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    server = RemoteServer(name=data["name"], description=data["description"], purpose=data["purpose"],
                          provider=data["provider"], config=json.dumps(config),
                          secrets=secret_box.encrypt(secrets) if secrets else None,
                          url=store.display_address(data["provider"], config))
    db.add(server)
    db.commit()
    db.refresh(server)
    if isinstance(data["initial_check"], dict) and data["initial_check"].get("status"):
        _save_check(db, server, data["initial_check"])
    out = store.to_dict(server)
    if (providers.get_provider(data["provider"]) or {}).get("provisioned"):
        try:
            dep = deployers.start_brev_provision(db, server)
            out["provision_deployment_id"] = dep.id
        except DeployError as exc:
            out["provision_error"] = str(exc)
    return out


@router.post("/test")
async def test_settings(body: Dict[str, Any], db: Session = Depends(get_db)) -> Dict[str, Any]:
    data = _parse_body(body)
    stored: Dict[str, Any] = {}
    server_id = body.get("server_id")
    if server_id:
        existing = db.get(RemoteServer, int(server_id))
        if existing is not None:
            stored = store.server_secrets(existing)
            known = store.server_config(existing).get("host_fingerprint")
            same = (existing.provider == data["provider"]
                    and store.server_config(existing).get("host") == data["config"].get("host")
                    and store.server_config(existing).get("port") == data["config"].get("port"))
            if known and same:
                data["config"]["host_fingerprint"] = known
    try:
        config, secrets = store.normalise(data["provider"], data["purpose"], data["config"], data["secrets"], stored)
    except ValidationError as exc:
        return {"status": "unreachable", "ok": False, "reachable": False,
                "checks": [{"id": "config", "label": "Settings", "status": "fail", "detail": str(exc)}]}
    return await checks.run_checks(data["provider"], config, secrets)


@router.post("/check-all")
async def check_all(purpose: Optional[str] = None, db: Session = Depends(get_db)) -> Dict[str, Any]:
    q = db.query(RemoteServer)
    if purpose:
        q = q.filter(RemoteServer.purpose == purpose)
    servers = q.all()
    sem = asyncio.Semaphore(6)
    summary = {"healthy": 0, "degraded": 0, "unreachable": 0}

    async def _one(server: RemoteServer) -> Dict[str, Any]:
        async with sem:
            result = await _check(server)
        progress.report(f"Checked {server.name}: {result.get('status')}")
        return {"server_id": server.id, "name": server.name, **result}

    results = await asyncio.gather(*[_one(s) for s in servers])
    for server, result in zip(servers, results):
        _save_check(db, server, result)
        if result.get("status") in summary:
            summary[result["status"]] += 1
    return {"summary": summary, "results": results}


@router.post("/check")
async def legacy_check(body: Dict[str, Any]) -> Dict[str, Any]:
    url = str(body.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="URL must start with http:// or https://")
    result = await checks.run_checks("mcp_code_endpoint", {"url": url}, {})
    return {"reachable": result.get("reachable"), "status": result.get("status"), "checks": result.get("checks")}


@router.get("/deployments")
def recent_deployments(workflow_name: Optional[str] = None, limit: int = Query(50, ge=1, le=200),
                       db: Session = Depends(get_db)) -> Dict[str, Any]:
    q = db.query(RemoteDeployment)
    if workflow_name:
        q = q.filter(RemoteDeployment.target == workflow_name)
    rows = q.order_by(RemoteDeployment.id.desc()).limit(limit).all()
    names = {s.id: s.name for s in db.query(RemoteServer).all()}
    return {"deployments": [{**_dep(d, include_log=False), "server_name": names.get(d.server_id)} for d in rows]}


@router.get("/deployments/{deployment_id}")
def get_deployment(deployment_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    dep = db.get(RemoteDeployment, deployment_id)
    if dep is None:
        raise HTTPException(status_code=404, detail="Deployment not found.")
    return _dep(dep)


@router.post("/deployments/{deployment_id}/cancel")
def cancel_deployment(deployment_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    dep = db.get(RemoteDeployment, deployment_id)
    if dep is None:
        raise HTTPException(status_code=404, detail="Deployment not found.")
    if dep.kind != "command":
        raise HTTPException(status_code=422, detail="Only console commands can be stopped.")
    if deployers.cancel_command(dep.id):
        return {"status": "stopping"}
    if dep.status in ("queued", "running"):
        dep.status = "failed"
        dep.error = "Not running any more — stopped tracking it"
        dep.finished_at = _now()
        db.commit()
        return {"status": "cleared"}
    raise HTTPException(status_code=409, detail="This command has already finished")


# --------------------------------------------------------------------------- one server
@router.get("/{server_id}")
def get_server(server_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    return store.to_dict(_server(db, server_id))


@router.delete("/{server_id}")
def delete_server(server_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    server = _server(db, server_id)
    db.query(RemoteDeployment).filter(RemoteDeployment.server_id == server.id).delete(synchronize_session=False)
    db.delete(server)
    db.commit()
    return {"deleted": server_id}


@router.put("/{server_id}")
def update_server(server_id: int, body: Dict[str, Any], db: Session = Depends(get_db)) -> Dict[str, Any]:
    server = _server(db, server_id)
    old_cfg = store.server_config(server)
    old_secrets = store.server_secrets(server)
    provider_id = body.get("provider") or server.provider or "mcp_code_endpoint"
    purpose = body.get("purpose") or server.purpose or "tool"
    config = {**old_cfg, **(body.get("config") or {})}
    if body.get("url"):
        config["url"] = body["url"]
    try:
        clean, secrets = store.normalise(provider_id, purpose, config, body.get("secrets") or {}, old_secrets)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    same_host = (provider_id == server.provider and clean.get("host") == old_cfg.get("host")
                 and clean.get("port") == old_cfg.get("port"))
    if same_host and old_cfg.get("host_fingerprint"):
        clean["host_fingerprint"] = old_cfg["host_fingerprint"]
    else:
        clean.pop("host_fingerprint", None)
    connection_changed = (provider_id != server.provider
                          or {k: v for k, v in clean.items() if k != "host_fingerprint"}
                          != {k: v for k, v in old_cfg.items() if k != "host_fingerprint"})
    if body.get("name"):
        server.name = str(body["name"]).strip()
    if "description" in body:
        server.description = body.get("description") or ""
    server.provider, server.purpose = provider_id, purpose
    server.config = json.dumps(clean)
    server.secrets = secret_box.encrypt(secrets) if secrets else None
    server.url = store.display_address(provider_id, clean)
    if connection_changed or secrets != old_secrets:
        server.last_status = None
    db.commit()
    db.refresh(server)
    return store.to_dict(server)


@router.post("/{server_id}/check")
async def check_server(server_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    server = _server(db, server_id)
    result = await _check(server)
    _save_check(db, server, result)
    return result


@router.post("/{server_id}/provision")
def provision(server_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    server = _server(db, server_id)
    if not (providers.get_provider(server.provider) or {}).get("provisioned"):
        raise HTTPException(status_code=422, detail="This server type is not provisioned by the platform.")
    try:
        return _dep(deployers.start_brev_provision(db, server))
    except DeployError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/{server_id}/commands")
def run_command(server_id: int, body: CommandBody, db: Session = Depends(get_db)) -> Dict[str, Any]:
    server = _server(db, server_id)
    _require_ssh(server)
    try:
        return _dep(deployers.start_remote_command(db, server, command=body.command, preset=body.preset,
                                                   workflow=body.workflow, timeout=body.timeout))
    except DeployError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/{server_id}/build")
def build_stack(server_id: int, body: BuildBody, db: Session = Depends(get_db)) -> Dict[str, Any]:
    server = _server(db, server_id)
    _require_ssh(server)
    if not body.workflow.strip():
        raise HTTPException(status_code=422, detail="Choose a workflow.")
    try:
        command = deployers.build_compose_command(body.services, body.no_cache, body.pull, body.run_bootstrap,
                                                  body.start, body.force_recreate, body.remove_orphans,
                                                  body.build_args)
        dep = deployers.start_remote_command(db, server, command=command, workflow=body.workflow, timeout=3600,
                                             action="build", env=deployers.clean_env(body.env))
    except DeployError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return _dep(dep)


@router.post("/{server_id}/delete-workflow")
def delete_workflow(server_id: int, body: DeleteWorkflowBody, db: Session = Depends(get_db)) -> Dict[str, Any]:
    server = _server(db, server_id)
    _require_ssh(server)
    if body.confirm.strip() != body.workflow:
        raise HTTPException(status_code=422, detail="Type the workflow name to confirm the deletion")
    try:
        command = deployers.build_delete_command(body.workflow, body.stop_containers, body.remove_volumes,
                                                 body.remove_images)
        dep = deployers.start_remote_command(db, server, command=command, timeout=600, action="delete",
                                             target=body.workflow)
    except DeployError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return _dep(dep)


@router.post("/{server_id}/run-workflow")
async def run_workflow(server_id: int, body: RunWorkflowBody, db: Session = Depends(get_db)) -> Dict[str, Any]:
    from app.routes.workflows import start_workflow_execution
    from app.services.workflow_engine.engine import get_workflow

    server = _server(db, server_id)
    _require_ssh(server)
    definition = await asyncio.to_thread(get_workflow, body.workflow)
    if definition is not None:
        missing = [f.get("name") for f in definition.input_schema or []
                   if f.get("required") and body.input.get(f.get("name")) in (None, "")]
        if missing:
            raise HTTPException(status_code=422, detail=f"Missing required input(s): {', '.join(missing)}")
    try:
        info = await asyncio.to_thread(deployers.remote_env_info, store.server_config(server),
                                       store.server_secrets(server), body.workflow)
    except DeployError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:  # noqa: BLE001 - SSH failure
        raise HTTPException(status_code=502, detail=f"Could not read the workflow's settings on the server: {exc}")
    deployment = body.deployment_name or info.get("deployment_name")
    if not deployment:
        raise HTTPException(status_code=422, detail="The deployed workflow has no DEPLOYMENT_NAME in its .env.")
    if not info.get("service_account_sha256"):
        raise HTTPException(status_code=422, detail="The deployed worker has no Google credentials "
                                                    "(GOOGLE_SA_JSON_B64 in its .env).")
    namespace = info.get("temporal_namespace")
    if namespace and namespace != settings.TEMPORAL_NAMESPACE:
        raise HTTPException(status_code=422, detail=f"The worker polls Temporal namespace '{namespace}', not "
                                                    f"'{settings.TEMPORAL_NAMESPACE}'; it would never pick the "
                                                    f"run up.")
    warnings: List[str] = []
    if settings.WORKFLOW_WORKER_ENABLED and deployment == settings.DEPLOYMENT_NAME:
        warnings.append(f"This app's own worker also polls '{deployment}', so either worker may run it.")
    started = await start_workflow_execution(body.workflow, body.input, deployment)
    return {"execution_id": started.get("execution_id"), "status": started.get("status"),
            "workflow_name": body.workflow, "deployment_name": deployment, "warnings": warnings}


@router.get("/{server_id}/remote-workflows")
async def remote_workflows(server_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    server = _server(db, server_id)
    if (providers.get_provider(server.provider) or {}).get("transport") != "ssh":
        return {"supported": False, "workflows": []}
    try:
        rows = await asyncio.to_thread(deployers.list_remote_workflows, store.server_config(server),
                                       store.server_secrets(server))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Could not list the server's workflows: {exc}")
    return {"supported": True, "workflows": rows}


@router.get("/{server_id}/deployments")
def server_deployments(server_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    _server(db, server_id)
    rows = (db.query(RemoteDeployment).filter(RemoteDeployment.server_id == server_id)
            .order_by(RemoteDeployment.id.desc()).limit(50).all())
    return {"deployments": [_dep(d, include_log=False) for d in rows]}


@router.post("/{server_id}/send-tool")
async def send_tool(server_id: int, body: SendToolBody, db: Session = Depends(get_db)) -> Dict[str, Any]:
    server = _server(db, server_id)
    if (server.purpose or "tool") != "tool":
        return {"status": "error", "message": "This server receives workflows, not tools."}
    try:
        return await deployers.send_tool(db, server, body.tool_id)
    except Exception as exc:  # noqa: BLE001 - a soft error for the dialog
        return {"status": "error", "message": str(exc)}


@router.post("/{server_id}/deploy-workflow")
def deploy_workflow(server_id: int, body: Dict[str, Any], db: Session = Depends(get_db)) -> Dict[str, Any]:
    server = _server(db, server_id)
    if (server.purpose or "tool") != "workflow":
        raise HTTPException(status_code=422, detail="This server receives tools, not workflows.")
    name = str(body.get("workflow_name") or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="workflow_name is required.")
    options = {k: v for k, v in body.items() if k != "workflow_name"}
    try:
        return _dep(deployers.start_workflow_deployment(db, server, name, options))
    except DeployError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
