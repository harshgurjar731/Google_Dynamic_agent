"""Workspace isolation for the local database.

Registered models get ``workspace_id == current`` added to every ORM SELECT, UPDATE
and DELETE (``do_orm_execute``) and new rows are stamped with the current workspace
(``before_flush``). No current workspace means no filter (boot, platform admins,
``unscoped()``). Raw ``text()`` SQL is never filtered: tables queried that way are
shared by design and are not registered.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

from sqlalchemy import event, inspect, text
from sqlalchemy.orm import Session, with_loader_criteria

from app.auth.context import current_workspace_id

logger = logging.getLogger(__name__)

_SCOPED: List[type] = []
_installed = False
_default_workspace_id: Optional[str] = None


def register(*models: type) -> None:
    for model in models:
        if "workspace_id" not in model.__table__.columns:
            raise TypeError(f"{model.__name__} has no workspace_id column")
        if model not in _SCOPED:
            _SCOPED.append(model)


def scoped_models() -> List[type]:
    return list(_SCOPED)


def set_default_workspace(ws: Optional[str]) -> None:
    global _default_workspace_id
    _default_workspace_id = ws


def default_workspace_id() -> Optional[str]:
    return _default_workspace_id


def _criteria(state) -> None:
    ws = current_workspace_id()
    if not ws or not _SCOPED:
        return
    if not (state.is_select or state.is_update or state.is_delete):
        return
    if state.is_column_load or state.is_relationship_load:
        return
    if state.execution_options.get("skip_workspace_scope", False):
        return
    # ``ws`` must be a closure variable, never a default argument: SQLAlchemy caches the
    # lambda's SQL and tracks closure variables as bound parameters, but a default
    # argument is frozen into the cached statement, so every later request would be
    # filtered on the first request's workspace.
    opts = []
    for model in _SCOPED:
        opts.append(
            with_loader_criteria(
                model,
                lambda cls: cls.workspace_id == ws,
                include_aliases=True,
            )
        )
    state.statement = state.statement.options(*opts)


def _stamp(session: Session, _flush_context, _instances) -> None:
    if not _SCOPED:
        return
    ws = current_workspace_id() or _default_workspace_id
    if not ws:
        return
    scoped = tuple(_SCOPED)
    for obj in session.new:
        if isinstance(obj, scoped) and not getattr(obj, "workspace_id", None):
            obj.workspace_id = ws


def install() -> None:
    global _installed
    if _installed:
        return
    event.listen(Session, "do_orm_execute", _criteria)
    event.listen(Session, "before_flush", _stamp)
    _installed = True


def _engine_for(model: type):
    """The workflow engine's own engine for its models, else the main engine."""
    if model.__module__ == "app.services.workflow_engine.engine":
        try:
            from app.services.workflow_engine import engine as wf_engine

            return wf_engine._engine
        except Exception:  # pragma: no cover - engine module unavailable
            pass
    from app.database import engine

    return engine


def ensure_columns(default_ws: Optional[str]) -> Dict[str, int]:
    """Add ``workspace_id`` to scoped tables that lack it and backfill NULLs."""
    done: Dict[str, int] = {}
    seen = set()
    for model in _SCOPED:
        eng = _engine_for(model)
        if eng is None:
            continue
        table = model.__tablename__
        key = (id(eng), table)
        if key in seen:
            continue
        seen.add(key)
        try:
            insp = inspect(eng)
            if not insp.has_table(table):
                continue  # create_all will create it
            cols = {c["name"] for c in insp.get_columns(table)}
            with eng.begin() as conn:
                if "workspace_id" not in cols:
                    conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN workspace_id VARCHAR'))
                    conn.execute(
                        text(f'CREATE INDEX IF NOT EXISTS ix_{table}_workspace_id ON "{table}" (workspace_id)')
                    )
                rows = 0
                if default_ws:
                    res = conn.execute(
                        text(f'UPDATE "{table}" SET workspace_id=:ws WHERE workspace_id IS NULL'),
                        {"ws": default_ws},
                    )
                    rows = res.rowcount or 0
            done[table] = rows
        except Exception as exc:
            logger.warning("ensure_columns(%s) failed: %s", table, exc)
    return done


def count_rows(ws: str) -> Dict[str, int]:
    """Rows per scoped table owned by ``ws`` (a workspace with data cannot be deleted)."""
    counts: Dict[str, int] = {}
    seen = set()
    for model in _SCOPED:
        eng = _engine_for(model)
        if eng is None:
            continue
        table = model.__tablename__
        key = (id(eng), table)
        if key in seen:
            continue
        seen.add(key)
        try:
            with eng.connect() as conn:
                n = conn.execute(
                    text(f'SELECT COUNT(*) FROM "{table}" WHERE workspace_id=:ws'), {"ws": ws}
                ).scalar()
            if n:
                counts[table] = int(n)
        except Exception as exc:
            logger.debug("count_rows(%s) skipped: %s", table, exc)
    return counts
