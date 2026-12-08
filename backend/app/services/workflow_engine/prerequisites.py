"""What must be true before a workflow can run successfully.

Checked after a workflow is created and before every run. A run is refused (409) while
any blocking item is unmet, so a workflow never starts only to fail on a missing
activity, a deleted agent or a connector that was never connected. Never raises.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from app.config import settings
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep
from app.services.workflow_engine.validation import validate_workflow

logger = logging.getLogger(__name__)


def _item(key: str, category: str, title: str, status: str, detail: str = "", step_id: Optional[str] = None,
          instructions: Optional[List[str]] = None, action: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"id": key, "category": category, "title": title, "status": status, "blocking": status == "unmet",
            "detail": detail, "step_id": step_id, "instructions": instructions or [], "action": action}


def _type(step: WorkflowStep) -> str:
    return getattr(step.type, "value", step.type)


def _plain(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}))


def _rebuild(step_id: str) -> Dict[str, Any]:
    return {"type": "rebuild", "step_id": step_id, "label": "Build it now"}


# --------------------------------------------------------------------------- secrets
async def _secret_items(step: WorkflowStep, tool_name: str) -> List[Dict[str, Any]]:
    req = (step.config or {}).get("code_requirement") or {}
    names = [n for n in (req.get("secrets") or []) if n]
    if not names:
        return []
    from app.vault import store as vault_store

    try:
        vault = await asyncio.to_thread(vault_store.status, names, tool_name)
    except Exception:  # noqa: BLE001
        vault = {}
    env: Dict[str, Any] = {}
    if getattr(settings, "VAULT_ENV_FALLBACK", True):
        try:
            from app.services.tool_resolver import tool_resolver

            env = ((await tool_resolver.secrets_status(names)) or {}).get("secrets") or {}
        except Exception:  # noqa: BLE001
            env = {}
    block = bool(getattr(settings, "PREREQ_BLOCK_RUN_ON_MISSING", True))
    items = []
    for name in names:
        st = vault.get(name) or {}
        key = f"secret.{step.id}.{name}"
        if st.get("usable"):
            items.append(_item(key, "secret", f"Secret {name} is in the vault", "met", step_id=step.id))
            continue
        env_st = env.get(name) or {}
        if env_st.get("allowed") and env_st.get("set"):
            items.append(_item(key, "secret", f"Secret {name} is set on the tool service", "met",
                               "Read from the tool service's environment (vault fallback).", step.id))
            continue
        reason = st.get("reason") or "missing"
        secret_id = st.get("id")
        to = f"/settings?category=vault&secret={secret_id}" if secret_id else f"/settings?category=vault&create={name}"
        action = {"type": "vault", "name": name, "id": secret_id,
                  "label": "Open the vault entry" if secret_id else "Add it to the vault", "to": to}
        if reason == "expired":
            detail, fix = f"The vault entry {name} has expired.", [f"Open Settings → Vault, find {name} and set a "
                                                                    f"new value or a later expiry."]
        elif reason == "disabled":
            detail, fix = f"The vault entry {name} is disabled.", [f"Open Settings → Vault and enable {name}."]
        elif reason == "denied":
            detail, fix = (f"The vault entry {name} does not allow activity '{tool_name}' to use it.",
                           [f"Open Settings → Vault, edit {name} and add '{tool_name}' to its allowed consumers "
                            f"(or clear the list)."])
        elif reason == "vault_off":
            detail, fix = ("The vault is switched off (VAULT_ENABLED).",
                           ["Turn the vault on in Settings → Vault, then add the secret.",
                            f"Or set {name} in the tool service's environment and add it to SECRETS_ALLOWLIST."])
        else:
            detail, fix = (f"Activity '{tool_name}' needs the secret {name}, which is not set.",
                           [f"Add an entry named exactly {name} in Settings → Vault, with the value the activity "
                            f"needs.",
                            f"Or set {name} in the tool service's environment and add {name} to its "
                            f"SECRETS_ALLOWLIST."])
        items.append(_item(key, "secret", f"Secret {name} is missing", "unmet" if block else "warning", detail,
                           step.id, fix, action))
    return items


# --------------------------------------------------------------------------- activities
async def _activity_items(step: WorkflowStep) -> List[Dict[str, Any]]:
    from app.services.tool_resolver import tool_resolver

    cfg = step.config or {}
    name = cfg.get("tool_name")
    key = f"activity.{step.id}"
    if not name:
        return [_item(key, "activity", f"Step '{step.id}' has no activity", "unmet",
                      "No activity is bound to this step.", step.id,
                      ["Build the activity now, or open the workflow in the builder and pick one."], _rebuild(step.id))]
    versions = await tool_resolver.get_tool_versions(name)
    pinned = cfg.get("tool_version")
    approved = [v for v in versions if (v.get("status") or "").lower() in ("approved", "active")]
    pending = [v for v in versions if (v.get("status") or "").lower() in ("pending", "pending_approval")]
    usable = None
    if pinned not in (None, ""):
        usable = next((v for v in approved if str(v.get("version")) == str(pinned)), None)
    else:
        usable = next((v for v in approved if v.get("is_active")), None) or (approved[0] if approved else None)
    items: List[Dict[str, Any]] = []
    if usable is not None:
        tid = usable.get("id")
        items.append(_item(key, "activity", f"Activity {name} is ready", "met",
                           f"Version {usable.get('version')} is approved.", step.id,
                           action={"type": "link", "to": f"/workflows/activities/{tid}", "label": "View activity"}
                           if tid else None))
    elif pending:
        v = pending[0]
        spec = v.get("spec") or {}
        side = (spec.get("side_effects") or v.get("side_effects") or "none") not in ("none", None, "")
        detail = f"Version {v.get('version')} is waiting for approval."
        if side:
            detail += " It declares side effects, so a person must review it before it can run."
        items.append(_item(key, "activity", f"Activity {name} needs approval", "unmet", detail, step.id,
                           ["Open the activity, review its code and approve it."],
                           {"type": "approve", "tool_id": v.get("id"), "label": "Review and approve",
                            "to": f"/workflows/activities/{v.get('id')}"}))
    elif pinned not in (None, "") and versions:
        items.append(_item(key, "activity", f"Activity {name} version {pinned} is not approved", "unmet",
                           f"The step is pinned to version {pinned}, which is not approved.", step.id,
                           ["Build the activity again, or pin the step to an approved version in the builder."],
                           _rebuild(step.id)))
    else:
        detail = f"Activity '{name}' does not exist on the tool service"
        if cfg.get("code_requirement"):
            detail += " — it was deferred or could not be built during planning"
        items.append(_item(key, "activity", f"Activity {name} is missing", "unmet", detail + ".", step.id,
                           ["Build it now; the stored requirement is used."], _rebuild(step.id)))
    items += await _secret_items(step, name)
    return items


# --------------------------------------------------------------------------- agents
async def _agent_items(step: WorkflowStep, client: Any, libraries: Dict[str, Any]) -> List[Dict[str, Any]]:
    cfg = step.config or {}
    key = f"agent.{step.id}"
    agent_id = cfg.get("agent_id")
    if not agent_id and cfg.get("model"):
        return [_item(key, "agent", f"Step '{step.id}' uses model {cfg['model']}", "met", step_id=step.id)]
    if not agent_id:
        return [_item(key, "agent", f"Step '{step.id}' has no agent", "unmet", "No agent is bound to this step.",
                      step.id, ["Open the workflow in the builder, select the step and pick an agent."],
                      {"type": "link", "to": "/agents", "label": "Open agents"})]
    try:
        agent = _plain(await client.agents.get_async(agent_id))
    except Exception as exc:  # noqa: BLE001
        status = int(getattr(exc, "status", 0) or getattr(exc, "status_code", 0) or 0)
        detail = f"Agent {agent_id} no longer exists." if status == 404 else f"Could not reach the agent: {exc}"
        return [_item(key, "agent", f"Agent for step '{step.id}' is unavailable", "unmet", detail, step.id,
                      ["Pick another agent for this step in the builder, or recreate the agent."],
                      {"type": "link", "to": "/agents", "label": "Open agents"})]
    name = agent.get("name") or agent_id
    items = [_item(key, "agent", f"Agent {name} exists", "met", step_id=step.id)]
    from app.services import connector_service

    for i, raw in enumerate(agent.get("tools") or []):
        t = _plain(raw)
        if t.get("type") == "connector" and t.get("connector_id"):
            cid = t["connector_id"]
            try:
                c = await connector_service.get_connector(cid)
                if not c.get("is_authenticated"):
                    items.append(_item(f"{key}.connector.{cid}", "agent", f"{name}: connector {c.get('name')} is not "
                                       f"connected", "warning", "The agent cannot use it until it is connected.",
                                       step.id, action={"type": "link", "to": "/connectors", "label": "Connect"}))
            except Exception:  # noqa: BLE001
                items.append(_item(f"{key}.connector.{cid}", "agent", f"{name}: connector {cid} is missing",
                                   "warning", "The agent's connector no longer exists.", step.id))
        if t.get("type") == "document_library":
            for lid in t.get("library_ids") or []:
                lib = libraries.get(lid)
                if lib is None:
                    items.append(_item(f"{key}.library.{lid}", "agent", f"{name}: library {lid} is missing",
                                       "warning", "The agent's document library no longer exists.", step.id))
                elif not lib.get("document_count"):
                    items.append(_item(f"{key}.library.{lid}", "agent", f"{name}: library {lib.get('name')} is "
                                       f"empty", "warning", "The agent searches a library with no documents.",
                                       step.id, action={"type": "link", "to": "/libraries", "label": "Add documents"}))
    return items


# --------------------------------------------------------------------------- connectors
async def _connector_items(step: WorkflowStep) -> List[Dict[str, Any]]:
    from app.services import connector_service

    cfg = step.config or {}
    key = f"connector.{step.id}"
    cid = cfg.get("connector_id") or cfg.get("connector_name")
    tool = cfg.get("tool_name")
    if not cid or not tool:
        return [_item(key, "connector", f"Step '{step.id}' has no connector tool", "unmet",
                      "Pick a connector and one of its tools in the builder.", step.id)]
    try:
        c = await connector_service.get_connector(cid)
    except Exception as exc:  # noqa: BLE001
        return [_item(key, "connector", f"Connector {cid} could not be found", "unmet", str(exc), step.id,
                      ["Open Connectors and check that the connector still exists."],
                      {"type": "link", "to": "/connectors", "label": "Open connectors"})]
    name = c.get("name") or cid
    if not c.get("is_authenticated") and (c.get("auth_type") or "none") != "none":
        return [_item(key, "connector", f"Connector {name} is not connected", "unmet",
                      f"Step '{step.id}' calls {name}.{tool}, which needs credentials.", step.id,
                      [f"Open Connectors, select {name} and click Connect."],
                      {"type": "link", "to": f"/connectors?connector={c.get('id')}", "label": "Connect"})]
    if not c.get("active", True):
        return [_item(key, "connector", f"Connector {name} is not active", "warning",
                      "The connector record reports it inactive; the call may still work.", step.id)]
    return [_item(key, "connector", f"Connector {name} is connected", "met", step_id=step.id)]


# --------------------------------------------------------------------------- inputs
def _input_items(definition: WorkflowDefinition) -> List[Dict[str, Any]]:
    from app.workflow_inputs import schema as input_schema

    items: List[Dict[str, Any]] = []
    fields = input_schema.declared_fields(definition)
    required = [f["name"] for f in fields if f.get("required")]
    if required:
        items.append(_item("inputs.required", "input", "Required inputs", "info",
                           "A run needs: " + ", ".join(required) + "."))
    for f in input_schema.file_fields(definition):
        exists = False
        try:
            from app.workflow_inputs import documents

            exists = bool(documents.library_for(definition.name, f["name"]))
        except Exception:  # noqa: BLE001
            pass
        detail = (f"Accepts {input_schema.describe_accept(f)}, up to {input_schema.max_size_mb(f):g} MB per file. "
                  + ("Its library exists." if exists else "Its library is created with the first upload."))
        items.append(_item(f"input.{f['name']}", "input", f"Document input {f['name']}", "info", detail))
    return items


# --------------------------------------------------------------------------- main
async def check_prerequisites(definition: WorkflowDefinition, client: Any = None) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    try:
        validation = validate_workflow(definition)
        if validation.valid:
            items.append(_item("validation", "validation", "Workflow definition is valid", "met"))
        else:
            for i, issue in enumerate(i for i in validation.issues if i.severity == "error"):
                where = issue.step_id
                items.append(_item(f"validation.{i}", "validation", issue.message, "unmet", f"[{issue.code}]", where,
                                   [f"Open the workflow in the builder and select step '{where}', fix it, and save."
                                    if where else "Open the workflow in the builder, fix it, and save."],
                                   {"type": "link", "to": f"/workflows/{definition.name}/edit",
                                    "label": "Open in builder"}))
        if client is None:
            from app.dependencies import get_ai_client

            client = get_ai_client()
        tool_steps = [s for s in definition.steps if _type(s) == "tool"]
        agent_steps = [s for s in definition.steps if _type(s) == "agent"]
        conn_steps = [s for s in definition.steps if _type(s) == "connector"]
        tool_service_up = False
        if tool_steps:
            from app.services import bundled_tools
            from app.services.tool_resolver import tool_resolver

            tool_service_up = bundled_tools.enabled() or await tool_resolver.health_check()
            if tool_service_up:
                items.append(_item("tool_service", "service", "Tool service is running", "met"))
            else:
                items.append(_item("tool_service", "service", "Tool service is not reachable", "unmet",
                                   f"The tool service did not answer at {settings.TOOL_SERVICE_URL}.", None,
                                   ["Start it: docker compose up -d tool-service",
                                    "Check TOOL_SERVICE_URL in Settings → Tool connection.",
                                    "Then check again."],
                                   {"type": "link", "to": "/health", "label": "Open health"}))
        libraries: Dict[str, Any] = {}
        if agent_steps:
            try:
                from app.services import library_service

                libraries = {lib["id"]: lib for lib in await library_service.list_libraries()}
            except Exception:  # noqa: BLE001
                libraries = {}
        jobs = []
        if tool_service_up:
            jobs += [_activity_items(s) for s in tool_steps]
        jobs += [_agent_items(s, client, libraries) for s in agent_steps]
        jobs += [_connector_items(s) for s in conn_steps]
        for res in await asyncio.gather(*jobs, return_exceptions=True):
            if isinstance(res, Exception):
                items.append(_item(f"check.{len(items)}", "check", "A prerequisite could not be checked", "warning",
                                   f"{type(res).__name__}: {res}"))
            else:
                items.extend(res)
        items += _input_items(definition)
        if not definition.is_deployed:
            items.append(_item("deployment", "deployment", "Registered on the workflow server", "warning",
                               "The workflow is not deployed; runs use the local engine instead of the Temporal "
                               "worker."))
    except Exception as exc:  # noqa: BLE001 - never raises
        logger.warning("Prerequisite check for %s failed: %s", definition.name, exc)
        items.append(_item("check.failed", "check", "A prerequisite could not be checked", "warning", str(exc)))
    blocking = sum(1 for i in items if i["blocking"])
    warnings = sum(1 for i in items if i["status"] == "warning")
    return {"workflow_name": definition.name, "ready": blocking == 0, "blocking_count": blocking,
            "warning_count": warnings, "items": items}
