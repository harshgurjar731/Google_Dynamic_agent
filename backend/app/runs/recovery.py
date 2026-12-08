"""Clean-up at startup, after ``store.mark_interrupted``.

Removes the unused agents, activities and libraries that interrupted workflow plans left
behind (each in its own workspace, with its own Google credentials), and marks ingests
left in progress as failed. Each created item was logged the moment it was made, which
is what makes this possible; the outcome is stored so reclaiming happens once.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from app.runs import store
from app.runs.models import PipelineRunRecord

logger = logging.getLogger(__name__)

_LOOKBACK = timedelta(days=7)


def _pending_runs() -> List[Dict[str, Any]]:
    from app.auth.context import unscoped

    db = store._session()
    if db is None:
        return []
    try:
        with unscoped():
            since = datetime.now(timezone.utc) - _LOOKBACK
            rows = (db.query(PipelineRunRecord)
                    .filter(PipelineRunRecord.kind == "workflow_plan", PipelineRunRecord.status == "interrupted",
                            PipelineRunRecord.updated_at >= since.replace(tzinfo=None)).all())
            return [{"id": r.id, "workspace_id": r.workspace_id, "result": r.result} for r in rows
                    if not (isinstance(r.result, dict) and "reclaimed" in r.result)]
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not look for interrupted plans: %s", exc)
        return []
    finally:
        db.close()


def _items_of(run_id: str) -> List[Dict[str, Any]]:
    created: List[Dict[str, Any]] = []
    removed = set()
    for ev in store.events_with_times(run_id):
        data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        if ev["event"] == "plan_item_created":
            item = data.get("item") if isinstance(data.get("item"), dict) else data
            created.append(dict(item))
        elif ev["event"] == "plan_rolled_back":
            for it in data.get("items") or []:
                if isinstance(it, dict) and it.get("removed", it.get("ok", True)):
                    removed.add((it.get("kind"), it.get("ref") or it.get("id")))
    return [c for c in created if (c.get("kind"), c.get("ref") or c.get("id")) not in removed]


def _store_outcome(run_id: str, result: Dict[str, Any]) -> None:
    from app.auth.context import unscoped

    db = store._session()
    if db is None:
        return
    try:
        with unscoped():
            row = db.get(PipelineRunRecord, run_id)
            if row is not None:
                merged = dict(row.result or {}) if isinstance(row.result, dict) else {}
                merged["reclaimed"] = result
                row.result = merged
                db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("Could not store the reclaim outcome of run %s: %s", run_id, exc)
    finally:
        db.close()


def _count(value: Any) -> int:
    """``plan_control.reclaim_unused`` reports counts; a list of items counts as its length."""
    if isinstance(value, (list, tuple, set)):
        return len(value)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


async def reclaim_interrupted_plans() -> Dict[str, int]:
    from app.auth.context import use_workspace
    from app.core.context import PipelineContext
    from app.dependencies import get_ai_client
    from app.layers.workflow import plan_control

    totals = {"runs": 0, "removed": 0, "left": 0}
    for run in _pending_runs():
        items = _items_of(run["id"])
        outcome: Dict[str, Any]
        try:
            with use_workspace(run["workspace_id"]):
                ctx = PipelineContext(query="", client=get_ai_client())
                ctx.metadata[plan_control.CREATED_KEY] = items
                report = await plan_control.reclaim_unused(ctx, "the plan was interrupted by a server restart")
            report = report if isinstance(report, dict) else {}
            outcome = {"removed": _count(report.get("removed")), "left": _count(report.get("left")),
                       "items": report.get("items") or []}
        except Exception as exc:  # noqa: BLE001 - recorded, never retried
            logger.warning("Could not reclaim what run %s left behind: %s", run["id"], exc)
            outcome = {"removed": 0, "left": len(items), "error": str(exc)}
        _store_outcome(run["id"], outcome)
        totals["runs"] += 1
        totals["removed"] += outcome.get("removed", 0)
        totals["left"] += outcome.get("left", 0)
    return totals


def close_stuck_work() -> Dict[str, int]:
    from app.auth.context import unscoped

    out = {"documents": 0, "knowledge_sources": 0}
    db = store._session()
    if db is None:
        return out
    try:
        with unscoped():
            try:
                from app.rag.models import RagDocument

                docs = db.query(RagDocument).filter(RagDocument.status.in_(("indexing", "extracting"))).all()
                for d in docs:
                    d.status = "failed"
                    d.error = "Interrupted by a server restart. Extract it again."
                out["documents"] = len(docs)
            except Exception as exc:  # noqa: BLE001
                logger.debug("rag documents not checked: %s", exc)
            try:
                from app.knowledge.models import KnowledgeSource

                srcs = db.query(KnowledgeSource).filter(KnowledgeSource.status == "pending").all()
                for s in srcs:
                    s.status = "failed"
                    s.message = "Interrupted by a server restart while it was being read. Add it again."
                out["knowledge_sources"] = len(srcs)
            except Exception as exc:  # noqa: BLE001
                logger.debug("knowledge sources not checked: %s", exc)
            db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("Could not close out stuck work: %s", exc)
    finally:
        db.close()
    return out
