"""Propose, apply, discard and undo changes to a saved workflow; manage its versions.

A proposal is applied only onto the definition it was computed against (otherwise the
diff the user reviewed would not describe what applying does), and applying keeps the
server fields, so a revision can never make a workflow look published.
"""
from __future__ import annotations

import asyncio
import copy
import logging
from typing import Any, Dict, List, Optional

from app.core.context import PipelineContext
from app.core.specs import WorkflowRevisionSpec
from app.services.workflow_engine.models import WorkflowDefinition
from app.workflow_revisions import store

logger = logging.getLogger(__name__)


class RevisionError(Exception):
    status_code = 400

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class RevisionNotFound(RevisionError):
    status_code = 404


class RevisionConflict(RevisionError):
    status_code = 409


class RevisionInvalid(RevisionError):
    status_code = 422


def _engine():
    from app.services.workflow_engine import engine

    return engine


def ensure_workflow(name: str) -> WorkflowDefinition:
    wf = _engine().get_workflow(name)
    if wf is None:
        raise RevisionNotFound(f"Workflow '{name}' not found.")
    return wf


def _describe_operations(operations: List[Dict[str, Any]]) -> str:
    from app.workflow_revisions.fix_plan import _op_title

    return "; ".join(_op_title(op) for op in operations or []) or "Edit the workflow"


def _layer_trace(ctx: PipelineContext, pipeline: Any) -> List[Dict[str, Any]]:
    labels = {}
    try:
        labels = {m["name"]: m.get("label") for m in pipeline.flat_manifest()}
    except Exception:  # noqa: BLE001
        pass
    order: List[str] = []
    final: Dict[str, Dict[str, Any]] = {}
    for ev in ctx.events:
        if ev.event != "layer" or not isinstance(ev.data, dict):
            continue
        name = ev.data.get("name")
        if name not in final:
            order.append(name)
        final[name] = {"name": name, "state": ev.data.get("state"), "summary": ev.data.get("summary"),
                       "ms": ev.data.get("ms"), "label": labels.get(name) or name}
    return [final[n] for n in order]


async def propose(client: Any, name: str, instruction: str = "", focus_step_ids: Optional[List[str]] = None,
                  operations: Optional[List[Dict[str, Any]]] = None, origin: str = "editor",
                  execution_id: Optional[str] = None, event_queue: Any = None) -> Dict[str, Any]:
    from app.layers import revision_pipeline

    ensure_workflow(name)
    instruction = (instruction or "").strip()
    if not instruction and not operations:
        raise RevisionInvalid("Say what should change, or choose an edit.")
    spec = WorkflowRevisionSpec(workflow_name=name, instruction=instruction or _describe_operations(operations or []),
                                focus_step_ids=list(focus_step_ids or []), origin=origin, execution_id=execution_id)
    if operations:
        spec.operations = list(operations)
        spec.operations_given = True
    ctx = PipelineContext(query=spec.instruction, stream=event_queue is not None, client=client)
    ctx.revision_spec = spec
    ctx.event_queue = event_queue
    await revision_pipeline.execute(ctx)
    if not spec.revision_id:
        raise RevisionError(ctx.error or "The change could not be prepared.")
    try:
        await asyncio.to_thread(store.update_revision, spec.revision_id, trace=_layer_trace(ctx, revision_pipeline))
    except Exception as exc:  # noqa: BLE001
        logger.debug("revision trace not stored: %s", exc)
    return await asyncio.to_thread(store.get_revision, spec.revision_id)


def _keep_server_fields(definition: WorkflowDefinition, current: WorkflowDefinition) -> WorkflowDefinition:
    definition.name = current.name
    definition.id = current.id
    definition.is_deployed = current.is_deployed
    definition.archived = current.archived
    definition.published_hash = current.published_hash
    if current.is_deployed and not current.published_hash:
        definition.published_hash = current.semantic_hash()
    return definition


def apply(name: str, revision_id: str, allow_errors: bool = False) -> Dict[str, Any]:
    """Run in a thread."""
    from app.services.workflow_engine.validation import validate_workflow

    current = ensure_workflow(name)
    rev = store.get_revision(revision_id)
    if rev is None or rev["workflow_name"] != name:
        raise RevisionNotFound("That change was not found for this workflow.")
    status = rev["status"]
    if status == "applied":
        raise RevisionConflict("This change has already been applied.")
    if status == "discarded":
        raise RevisionConflict("This change was discarded.")
    if status != "proposed":
        raise RevisionConflict("This change is out of date — the workflow changed after it was proposed.")
    if rev.get("base_hash") and current.semantic_hash() != rev["base_hash"]:
        store.update_revision(revision_id, status="superseded")
        raise RevisionConflict("The workflow has changed since this was proposed, so the changes shown are no longer "
                               "accurate. Ask again to get a fresh proposal.")
    proposed = rev.get("proposed_definition")
    if not proposed:
        raise RevisionInvalid("This change has no proposed workflow to apply.")
    definition = WorkflowDefinition(**proposed)
    validation = validate_workflow(definition)
    if validation.error_count and not allow_errors:
        raise RevisionInvalid(f"Applying this would leave {validation.error_count} error(s) in the workflow. Apply "
                              f"anyway to keep working on it, or ask for a different change.")
    definition = _keep_server_fields(definition, current)
    if {s.id for s in definition.steps} != {s.id for s in current.steps}:
        definition.ui_layout = {}
    store.ensure_baseline(name, current)
    _engine().save_workflow(definition)
    version_no = store.record_version(name, definition, source="revision", label=rev.get("summary") or
                                      rev.get("instruction") or "", revision_id=revision_id)
    updated = store.update_revision(revision_id, status="applied", applied_version=version_no)
    store.supersede_open(name, except_id=revision_id)
    try:
        from app import learning

        learning.record_fix(name, updated or rev)
    except Exception as exc:  # noqa: BLE001
        logger.debug("learning record skipped: %s", exc)
    saved = _engine().get_workflow(name) or definition
    return {"revision": updated, "version_no": version_no, "workflow": saved.model_dump(mode="json"),
            "valid": validation.valid}


def discard(name: str, revision_id: str) -> Dict[str, Any]:
    rev = store.get_revision(revision_id)
    if rev is None or rev["workflow_name"] != name:
        raise RevisionNotFound("That change was not found for this workflow.")
    if rev["status"] in ("proposed", "needs_clarification"):
        rev = store.update_revision(revision_id, status="discarded") or rev
    return rev


def list_revisions(name: str, limit: int = 50) -> List[Dict[str, Any]]:
    return store.list_revisions(name, limit=limit, with_definition=True)


def get_revision(name: str, revision_id: str) -> Dict[str, Any]:
    rev = store.get_revision(revision_id)
    if rev is None or rev["workflow_name"] != name:
        raise RevisionNotFound("That change was not found for this workflow.")
    return rev


# --------------------------------------------------------------------------- versions
def list_versions(name: str) -> Dict[str, Any]:
    wf = ensure_workflow(name)
    current = wf.semantic_hash()
    published = wf.published_hash
    versions = store.list_versions(name)
    for v in versions:
        v["is_current"] = v.get("semantic_hash") == current
        v["is_published"] = bool(published) and v.get("semantic_hash") == published
    can_undo = any(v.get("semantic_hash") != current for v in versions)
    return {"workflow_name": name, "versions": versions, "can_undo": can_undo}


def get_version(name: str, version_no: int) -> Dict[str, Any]:
    v = store.get_version(name, version_no)
    if v is None:
        raise RevisionNotFound(f"Version {version_no} of '{name}' was not found.")
    return v


def _restore(name: str, definition_data: Dict[str, Any], label: str, source: str = "restore") -> Dict[str, Any]:
    current = ensure_workflow(name)
    definition = _keep_server_fields(WorkflowDefinition(**definition_data), current)
    store.ensure_baseline(name, current)
    _engine().save_workflow(definition)
    version_no = store.record_version(name, definition, source=source, label=label)
    store.supersede_open(name)
    saved = _engine().get_workflow(name) or definition
    return {"version_no": version_no, "workflow": saved.model_dump(mode="json")}


def restore_version(name: str, version_no: int) -> Dict[str, Any]:
    v = get_version(name, version_no)
    return _restore(name, v["definition"], f"Restored version {version_no}")


def undo(name: str) -> Dict[str, Any]:
    wf = ensure_workflow(name)
    current = wf.semantic_hash()
    for v in store.list_versions(name):
        if v.get("semantic_hash") != current:
            full = store.get_version(name, v["version_no"])
            if full and full.get("definition"):
                return _restore(name, full["definition"], f"Undo — back to version {v['version_no']}")
    raise RevisionConflict("There is no earlier version to go back to.")


def restore_definition(name: str, snapshot: Any, label: str) -> Optional[Dict[str, Any]]:
    """Used by verify layers when a repair did not help; no-op when nothing changed."""
    wf = ensure_workflow(name)
    data = snapshot.model_dump(mode="json") if hasattr(snapshot, "model_dump") else copy.deepcopy(snapshot)
    if WorkflowDefinition(**data).semantic_hash() == wf.semantic_hash():
        return None
    return _restore(name, data, label)


async def suggestions(name: str, client: Any = None) -> List[Dict[str, Any]]:
    from app.services.workflow_engine.rule_validation import validate_with_rules
    from app.workflow_revisions.suggestions import suggestions_for

    wf = ensure_workflow(name)
    result = await validate_with_rules(wf, client)
    return suggestions_for(result.issues)


def record_external_change(name: str, previous: Optional[WorkflowDefinition], saved: WorkflowDefinition,
                           source: str = "builder", label: str = "") -> Optional[int]:
    """Version a builder save; supersede open proposals only when it really changed. Best effort."""
    try:
        before = None
        if previous is not None:
            before = store.record_version(name, previous, source="baseline", label="Original") \
                if not store.list_versions(name) else store.list_versions(name)[0]["version_no"]
        number = store.record_version(name, saved, source=source, label=label or "Edited in the builder")
        if before is None or number != before:
            store.supersede_open(name)
        return number
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not version the change to %s: %s", name, exc)
        return None
