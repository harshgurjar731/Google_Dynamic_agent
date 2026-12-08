"""Persistence, versioning and loading of built tools.

Registration is atomic in the way that matters: the import is proven in the
sandbox before anything is written (check → temp file → os.replace → commit →
activate), and the module is loaded only after the commit. Approved code runs
in this process: `load` imports it into the service interpreter.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import os
import re
import sys
import tempfile
import threading
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.config import settings
from app.models import ToolRecord
from app.synthesis.sandbox import check_imports
from app.synthesis.spec import SynthesisSpec

logger = logging.getLogger(__name__)

_cache: dict[tuple[str, int], Callable[..., Any]] = {}
_lock = threading.RLock()
_REF_RE = re.compile(r"^(?P<name>[^@]+)@v?(?P<n>\d+)$")


class RegistrationError(Exception):
    """A verified build could not be installed."""


# ── lookup ──────────────────────────────────────────────────────────────


def parse_ref(ref: str) -> tuple[str, int | None]:
    """"name@3" / "name@v3" → ("name", 3); "name" → ("name", None)."""
    m = _REF_RE.match((ref or "").strip())
    if m:
        return m.group("name"), int(m.group("n"))
    return (ref or "").strip(), None


def versions_of(db: Session, name: str) -> list[ToolRecord]:
    return (
        db.query(ToolRecord)
        .filter(ToolRecord.name == name)
        .order_by(ToolRecord.version_no.desc(), ToolRecord.id.desc())
        .all()
    )


def resolve(db: Session, name: str, version_no: int | None = None) -> ToolRecord | None:
    """The pinned version; else the active; else the newest approved; else the newest."""
    if version_no is not None:
        return db.query(ToolRecord).filter(ToolRecord.name == name, ToolRecord.version_no == version_no).first()
    rows = versions_of(db, name)
    for row in rows:
        if row.is_active and row.status == "approved":
            return row
    for row in rows:
        if row.status == "approved":
            return row
    return rows[0] if rows else None


def find_by_hash(db: Session, row_hash: str) -> ToolRecord | None:
    return db.query(ToolRecord).filter(ToolRecord.hash == row_hash).first()


def next_version_no(db: Session, name: str) -> int:
    rows = versions_of(db, name)
    return (max((r.version_no or 0) for r in rows) + 1) if rows else 1


def _loads(text: str | None) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def spec_of(record: ToolRecord) -> SynthesisSpec:
    data = _loads(record.spec_json)
    if isinstance(data, dict):
        return SynthesisSpec.from_dict(data)
    schema = _loads(record.schema_json) or {}
    fn = schema.get("function", schema) if isinstance(schema, dict) else {}
    return SynthesisSpec(
        name=record.name,
        description=fn.get("description", "") if isinstance(fn, dict) else "",
        purpose=record.purpose if record.purpose in ("tool", "activity") else "tool",
        kind=record.kind if record.kind in ("pure", "http") else "pure",
        input_schema=(fn.get("parameters") if isinstance(fn, dict) else None) or {"type": "object", "properties": {}},
        output_schema=_loads(record.output_schema_json),
        side_effects=record.side_effects or "none",
        origin="legacy",
    )


def input_schema_of(record: ToolRecord) -> dict[str, Any]:
    return spec_of(record).input_schema


def output_schema_of(record: ToolRecord) -> dict[str, Any] | None:
    out = _loads(record.output_schema_json)
    return out if isinstance(out, dict) else spec_of(record).output_schema


# ── writing ─────────────────────────────────────────────────────────────


def version_hash(spec_hash: str, code: str) -> str:
    return hashlib.sha256(f"{spec_hash}:{code}".encode("utf-8")).hexdigest()


def _tools_dir() -> str:
    path = settings.DYNAMIC_TOOLS_DIR
    os.makedirs(path, exist_ok=True)
    return path


def write_module(code: str, name: str, version_no: int, row_hash: str) -> str:
    problem = check_imports(code)
    if problem:
        raise RegistrationError(f"module failed to import in the sandbox: {problem}")
    directory = _tools_dir()
    fd, tmp = tempfile.mkstemp(prefix=f".{name}_", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(code)
        final = os.path.join(directory, f"{name}_v{version_no}_{row_hash[:8]}.py")
        os.replace(tmp, final)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return final.replace("\\", "/")


def create_version(
    db: Session,
    spec: SynthesisSpec,
    code: str,
    status: str = "pending_approval",
    report: dict[str, Any] | None = None,
    test_plan: dict[str, Any] | None = None,
    review_required: bool = False,
    spec_hash: str | None = None,
    version_label: str | None = None,
    row_hash: str | None = None,
    version_no: int | None = None,
) -> ToolRecord:
    spec_hash = spec_hash or spec.content_hash()
    row_hash = row_hash or version_hash(spec_hash, code)
    existing = find_by_hash(db, row_hash)
    if existing is not None:
        return existing
    taken = version_no is not None and db.query(ToolRecord).filter(
        ToolRecord.name == spec.name, ToolRecord.version_no == version_no
    ).first() is not None
    if version_no is None or taken:
        version_no = next_version_no(db, spec.name)
    module_path = write_module(code, spec.name, version_no, row_hash) if status == "approved" else None
    record = ToolRecord(
        name=spec.name,
        hash=row_hash,
        version=version_label or f"{version_no}.0.0",
        schema_json=json.dumps(spec.tool_schema()),
        source_code=code,
        module_path=module_path,
        status=status,
        sandbox_output=json.dumps((report or {}).get("cases"), default=str) if report else None,
        purpose=spec.purpose,
        version_no=version_no,
        is_active=False,
        kind=spec.kind,
        side_effects=spec.side_effects,
        output_schema_json=json.dumps(spec.output_schema) if spec.output_schema is not None else None,
        spec_json=json.dumps(spec.to_dict(), default=str),
        test_plan_json=json.dumps(test_plan, default=str) if test_plan is not None else None,
        report_json=json.dumps(report, default=str) if report is not None else None,
        review_required=bool(review_required),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    if status == "approved":
        activate(db, record)
    return record


def approve(db: Session, record: ToolRecord) -> ToolRecord:
    if not record.module_path or not os.path.exists(record.module_path):
        record.module_path = write_module(record.source_code, record.name, record.version_no or 1, record.hash)
    record.status = "approved"
    db.commit()
    return activate(db, record)


def activate(db: Session, record: ToolRecord) -> ToolRecord:
    if record.status != "approved":
        raise RegistrationError(f"version {record.version_no} of '{record.name}' is '{record.status}', not approved")
    for other in versions_of(db, record.name):
        if other.id != record.id and other.is_active:
            other.is_active = False
    record.is_active = True
    db.commit()
    db.refresh(record)
    try:
        load(record, force=True)
    except Exception as e:  # noqa: BLE001 — loading is retried on first call
        logger.warning("activated %s@%s but could not load it yet: %s", record.name, record.version_no, e)
    return record


# ── loading ─────────────────────────────────────────────────────────────


def load(record: ToolRecord, force: bool = False) -> Callable[..., Any]:
    key = (record.name, int(record.version_no or 1))
    with _lock:
        if not force and key in _cache:
            return _cache[key]
        path = record.module_path
        if not path or not os.path.exists(path):
            if record.status != "approved":
                raise RegistrationError(f"'{record.name}' v{key[1]} has no module on disk")
            directory = _tools_dir()
            path = os.path.join(directory, f"{record.name}_v{key[1]}_{(record.hash or '')[:8]}.py").replace("\\", "/")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(record.source_code or "")
        mod_name = f"dyn_{record.name}_v{key[1]}"
        spec = importlib.util.spec_from_file_location(mod_name, path)
        if spec is None or spec.loader is None:
            raise RegistrationError(f"cannot import '{path}'")
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(mod_name, None)
            raise
        run = getattr(module, "run", None)
        if not callable(run):
            raise RegistrationError(f"'{record.name}' v{key[1]} defines no callable `run`")
        _cache[key] = run
        return run


def evict(name: str, version_no: int | None = None) -> None:
    with _lock:
        for key in [k for k in _cache if k[0] == name and (version_no is None or k[1] == version_no)]:
            _cache.pop(key, None)
            sys.modules.pop(f"dyn_{key[0]}_v{key[1]}", None)


def clear_cache() -> None:
    with _lock:
        for name, n in list(_cache):
            sys.modules.pop(f"dyn_{name}_v{n}", None)
        _cache.clear()


def delete_name(db: Session, name: str) -> int:
    rows = versions_of(db, name)
    for row in rows:
        if row.module_path and os.path.exists(row.module_path):
            try:
                os.remove(row.module_path)
            except OSError as e:
                logger.warning("could not remove %s: %s", row.module_path, e)
        db.delete(row)
    db.commit()
    evict(name)
    return len(rows)


def warm(db: Session) -> int:
    loaded = 0
    for row in db.query(ToolRecord).filter(ToolRecord.is_active.is_(True), ToolRecord.status == "approved").all():
        try:
            load(row)
            loaded += 1
        except Exception as e:  # noqa: BLE001
            logger.warning("could not load %s@%s at start-up: %s", row.name, row.version_no, e)
    return loaded
