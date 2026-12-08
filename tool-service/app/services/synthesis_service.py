"""Actions on existing tool versions: approve, reject (with roll-back), delete,
hand edits (verified, saved as a new version), import of known-good code, and
activation. Code generation itself lives in `app.synthesis`.

Every function returns a `{status, message, tool_name, ...}` dict and never raises.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models import ToolRecord
from app.synthesis import registry
from app.synthesis.profiles import get_profile
from app.synthesis.spec import SynthesisSpec, normalise_input_schema
from app.synthesis.testplan import TestPlan
from app.synthesis.verifiers import verify_candidate, verify_static

logger = logging.getLogger(__name__)

PREDEFINED_TOOL_NAMES = ("get_weather", "calculate", "search_knowledge", "create_document", "send_email")


def _err(message: str, tool_name: str = "") -> dict[str, Any]:
    return {"status": "error", "message": message, "tool_name": tool_name}


def _get(db: Session, tool_id: int) -> Optional[ToolRecord]:
    return db.get(ToolRecord, tool_id)


def approve_tool(db: Session, tool_id: int) -> dict[str, Any]:
    record = _get(db, tool_id)
    if record is None:
        return _err("Tool not found")
    if record.status != "pending_approval":
        return _err(f"Tool status is '{record.status}', not pending_approval", record.name)
    try:
        registry.approve(db, record)
    except registry.RegistrationError as e:
        db.rollback()
        return _err(f"Could not install: {e}", record.name)
    return {"status": "approved", "message": f"Version {record.version_no} approved and active",
            "tool_name": record.name, "tool_id": record.id, "version": record.version_no}


def reject_tool(db: Session, tool_id: int) -> dict[str, Any]:
    record = _get(db, tool_id)
    if record is None:
        return _err("Tool not found")
    was_active = bool(record.is_active)
    record.status = "rejected"
    record.is_active = False
    db.commit()
    registry.evict(record.name, record.version_no)
    message = f"Version {record.version_no} rejected"
    if was_active:
        for other in registry.versions_of(db, record.name):
            if other.id != record.id and other.status == "approved":
                try:
                    registry.activate(db, other)
                    message += f"; version {other.version_no} is active again"
                except registry.RegistrationError as e:
                    logger.warning("could not roll back %s to v%s: %s", record.name, other.version_no, e)
                break
    return {"status": "rejected", "message": message, "tool_name": record.name}


def delete_tool(db: Session, tool_id: int) -> dict[str, Any]:
    record = _get(db, tool_id)
    if record is None:
        return _err("Tool not found")
    name = record.name
    if name in PREDEFINED_TOOL_NAMES:
        return _err(f"Cannot delete predefined native tool '{name}'", name)
    if record.status in ("pending_approval", "rejected") and not record.is_active:
        if record.module_path and os.path.exists(record.module_path):
            try:
                os.remove(record.module_path)
            except OSError:
                pass
        db.delete(record)
        db.commit()
        registry.evict(name, record.version_no)
        return {"status": "deleted", "message": f"Version {record.version_no} of '{name}' deleted", "tool_name": name}
    count = registry.delete_name(db, name)
    return {"status": "deleted", "message": f"'{name}' deleted ({count} version(s))", "tool_name": name}


def update_tool(db: Session, tool_id: int, code: str, description: Optional[str] = None,
                purpose: Optional[str] = None) -> dict[str, Any]:
    record = _get(db, tool_id)
    if record is None:
        return _err("Tool not found")
    spec = registry.spec_of(record)
    if description:
        spec.description = description
    if purpose in ("tool", "activity"):
        spec.purpose = purpose
    if code == record.source_code and not description and not purpose:
        return {"status": "unchanged", "message": "No change", "tool_name": record.name}
    profile = get_profile(spec.purpose)
    if record.name in PREDEFINED_TOOL_NAMES:
        verdict = verify_static(code, profile.extra_forbidden_modules(spec))
    else:
        plan = None
        if record.test_plan_json:
            try:
                plan = TestPlan.from_dict(json.loads(record.test_plan_json))
            except (ValueError, TypeError):
                plan = None
        if plan is None or not plan.cases:
            plan = profile.build_test_plan(spec, [])
        verdict = verify_candidate(spec, profile, plan, code)
    if not verdict.ok:
        return _err(f"The edited code failed verification at '{verdict.stage}': {(verdict.diagnostic or '')[-3000:]}",
                    record.name)
    tested = verdict.repaired_code or code
    status = "approved" if record.status == "approved" else "pending_approval"
    try:
        new = registry.create_version(
            db, spec, tested, status=status,
            report={"history": f"hand edit of v{record.version_no}", "cases": [c.to_dict() for c in verdict.cases]},
            test_plan=None, review_required=bool(record.review_required),
        )
    except registry.RegistrationError as e:
        db.rollback()
        return _err(f"Could not install: {e}", record.name)
    if new.id == record.id:
        return {"status": "unchanged", "message": "No change", "tool_name": record.name}
    return {"status": new.status, "message": f"Saved as version {new.version_no}", "tool_name": new.name,
            "tool_id": new.id, "version": new.version_no}


def import_tool(db: Session, name: str, schema: dict[str, Any], source_code: str, row_hash: Optional[str] = None,
                version: str = "1.0.0", purpose: str = "tool", version_no: Optional[int] = None) -> dict[str, Any]:
    if row_hash:
        existing = registry.find_by_hash(db, row_hash)
        if existing is not None:
            return {"status": "exists", "message": "Tool already present", "tool_name": existing.name,
                    "tool_id": existing.id, "version": existing.version_no}
    fn = schema.get("function", schema) if isinstance(schema, dict) else {}
    spec = SynthesisSpec(
        name=name,
        description=(fn.get("description") if isinstance(fn, dict) else "") or "",
        purpose=purpose if purpose in ("tool", "activity") else "tool",
        input_schema=normalise_input_schema((fn.get("parameters") if isinstance(fn, dict) else None) or {}),
        origin="import",
    )
    try:
        record = registry.create_version(
            db, spec, source_code, status="approved", report={"history": "imported"},
            version_label=version, row_hash=row_hash, version_no=version_no,
        )
    except registry.RegistrationError as e:
        db.rollback()
        return _err(f"Could not install: {e}", name)
    return {"status": "imported", "message": f"Imported as version {record.version_no}", "tool_name": name,
            "tool_id": record.id, "version": record.version_no}


def activate_version(db: Session, tool_id: int) -> dict[str, Any]:
    record = _get(db, tool_id)
    if record is None:
        return _err("Tool not found")
    try:
        registry.activate(db, record)
    except registry.RegistrationError as e:
        return _err(str(e), record.name)
    return {"status": "active", "message": f"Version {record.version_no} is active", "tool_name": record.name,
            "tool_id": record.id, "version": record.version_no}
