"""The learning loop: fixes that keep recurring become proposed build guidance.

Each applied revision records which validation issue codes it resolved and the activity
code it rebuilt. After ``PROPOSE_AFTER`` occurrences a guidance item is proposed for a
person to approve on the Knowledge page. Nothing is applied automatically.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

from sqlalchemy import JSON, Column, DateTime, Integer, String

from app.database import Base

logger = logging.getLogger(__name__)

PROPOSE_AFTER = 3

_ADVICE: Dict[str, Tuple[str, str]] = {
    "dataflow.argument_shape": (
        "Match activity arguments to the declared input types",
        "When wiring an activity step, pass each argument data of the type its input schema declares: reference a "
        "record field for a record, a number for a number. Do not pass a whole text answer where a field is expected."),
    "dataflow.unknown_output_field": (
        "Reference only output fields that the earlier step declares",
        "A template may read step_<id>_output.<field> only when that step's output schema declares <field>. If the "
        "field is needed, add it to the producing step's output schema first."),
    "dataflow.unwired": (
        "Wire every required activity input",
        "Every required input of an activity step must be bound to a workflow input or an earlier step's output. "
        "Leaving one unwired makes the step fail at run time."),
    "transform.cannot_run": (
        "Write transform code the sandbox can run",
        "Transform code must use only the allowed names, read the workflow variables it is given, and assign its "
        "result to output (or be a single expression)."),
    "condition.cannot_evaluate": (
        "Write conditions over data that exists at that point",
        "A condition expression may read only workflow inputs and outputs of steps that ran before it, using the "
        "allowed operators. Compare declared fields, not free text."),
    "input.undeclared": (
        "Declare every run input the first step reads",
        "Any {{field}} the entry step reads must be a declared run input, so the run form asks for it and runs do "
        "not start with an empty value."),
    "activity.code_fix": (
        "Recurring activity code faults",
        "Activities keep needing code fixes after their first build. Give worked examples that cover edge cases "
        "(empty values, missing fields, units) when the activity is specified."),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


class BuildLesson(Base):
    __tablename__ = "build_lessons"

    id = Column(Integer, primary_key=True, autoincrement=True)
    workspace_id = Column(String, index=True)
    signature = Column(String, index=True, nullable=False)
    count = Column(Integer, default=0)
    examples = Column(JSON, default=list)
    proposed_item_id = Column(String, nullable=True)
    last_seen = Column(DateTime, default=_now)


try:
    from app.auth import scoping

    scoping.register(BuildLesson)
except Exception as exc:  # noqa: BLE001
    logger.debug("build_lessons not registered for scoping: %s", exc)


def _get(obj: Any, key: str, default: Any = None) -> Any:
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def signatures(revision: Any) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    validation = _get(revision, "validation") or {}
    for issue in validation.get("resolved") or []:
        code = _get(issue, "code") or ""
        detail = _get(issue, "message") or ""
        if code and (code, detail) not in out:
            out.append((code, detail))
    for item in (_get(revision, "plan") or {}).get("items") or []:
        if item.get("kind") == "code" and item.get("status") == "completed":
            pair = ("activity.code_fix", item.get("title") or "")
            if pair not in out:
                out.append(pair)
    return out


def _propose(signature: str, count: int, examples: List[str]) -> Any:
    from app.knowledge import store as knowledge_store

    title, advice = _ADVICE.get(signature, (f"Recurring fix: {signature}", f"Builds keep needing the fix {signature}."))
    recent = "; ".join(e for e in examples[-5:] if e)
    body = f"{advice}\n\nNeeded {count} times; recent cases: {recent}" if recent else f"{advice}\n\nNeeded {count} times."
    item = knowledge_store.upsert_item({
        "title": title, "kind": "guidance", "category": "anti_pattern", "audience": "builder", "subject": "workflow",
        "strength": "should", "status": "proposed", "body": body, "source": "learning",
    }, key=("title", "kind"))
    return _get(item, "id")


def record_fix(workflow_name: str, revision: Any) -> int:
    sigs = signatures(revision)
    if not sigs:
        return 0
    from app.database import SessionLocal

    if SessionLocal is None:
        return 0
    db = SessionLocal()
    try:
        for code, detail in sigs:
            row = db.query(BuildLesson).filter(BuildLesson.signature == code).first()
            if row is None:
                row = BuildLesson(signature=code, count=0, examples=[])
                db.add(row)
            row.count = (row.count or 0) + 1
            row.examples = (list(row.examples or []) + [f"{workflow_name}: {detail}"[:300]])[-5:]
            row.last_seen = _now()
            if row.count >= PROPOSE_AFTER and not row.proposed_item_id:
                try:
                    row.proposed_item_id = str(_propose(code, row.count, row.examples) or "") or None
                except Exception as exc:  # noqa: BLE001 - never breaks applying a fix
                    logger.warning("Could not propose guidance for %s: %s", code, exc)
        db.commit()
        return len(sigs)
    finally:
        db.close()
