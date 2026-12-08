"""Asks the user to settle prerequisites through a ``decision_required`` question of kind
``prerequisites`` and validates the answer. No value can travel through an answer:
a credential is stored in the vault first (``POST /vault/secrets``) and the answer
names the entry.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional

from app.build_prereqs import resolve
from app.build_prereqs.models import PrereqItem

logger = logging.getLogger(__name__)

KIND = "prerequisites"
OPTIONS = ["continue", "cancel"]
ACTIONS = ("vault", "text", "skip", "defer", "connector", "code", "database")
MAX_ROUNDS = 3
MAX_TEXT = 2000


def can_ask(ctx: Any) -> bool:
    q = getattr(ctx, "event_queue", None)
    return q is not None and callable(getattr(q, "ask", None))


def _vault_flags() -> Dict[str, Any]:
    from app.config import settings
    from app.vault import guard

    return {"enabled": bool(getattr(settings, "VAULT_ENABLED", True)), "admin_token_required": guard.required()}


async def ask(ctx: Any, items: List[PrereqItem], stage: str, title: str, subject: str, default: str = "continue",
              problems: Optional[List[str]] = None, round_no: int = 1) -> Dict[str, Any]:
    question = {"title": title, "stage": stage, "subject": subject, "items": [i.public() for i in items],
                "problems": list(problems or []), "round": round_no, "vault": _vault_flags(),
                "created": int(time.time() * 1000), "run_id": getattr(ctx.event_queue, "id", None)}
    return await ctx.event_queue.ask(KIND, question, OPTIONS, default)


def _settle_vault_answer(item: PrereqItem, ref: Any) -> Optional[str]:
    from app.vault import store as vault

    if not ref:
        return f"{item.label or item.name}: choose a vault entry."
    try:
        entry = vault.get_secret(str(ref))
    except Exception:  # noqa: BLE001
        entry = None
    if not entry:
        return f"{item.label or item.name}: the chosen vault entry no longer exists."
    if entry.get("status") != "active" or not entry.get("has_value"):
        return f"{item.label or item.name}: the vault entry {entry.get('name')} is not usable (expired or empty)."
    resolve.settle_vault(item, entry.get("id"), entry.get("name") or item.name)
    return None


async def _settle_connector(item: PrereqItem, connector_id: Any) -> Optional[str]:
    label = item.label or item.service or item.key
    if not connector_id:
        return f"{label}: choose a connector."
    try:
        from app.services import connector_service

        found = await connector_service.get_connector(str(connector_id))
    except Exception:  # noqa: BLE001
        found = None
    if not found or not found.get("id"):
        return f"{label}: the chosen connector no longer exists."
    resolve.settle_connector(item, found["id"], found.get("title") or found.get("name") or "")
    return None


def _settle_database(item: PrereqItem, connection_id: Any) -> Optional[str]:
    label = item.label or item.name
    if not connection_id:
        return f"{label}: choose a database connection, or connect one."
    from app.db_connections import store as db_store

    try:
        conn = db_store.get(connection_id)
    except Exception:  # noqa: BLE001
        conn = None
    if not conn:
        return f"{label}: the chosen database connection no longer exists."
    if item.access == "read_write" and conn.get("access") != "read_write":
        return (f"{label}: the work changes data, but {conn.get('name')} is read-only. Change its access on the "
                f"Databases page, or choose another connection.")
    resolve.settle_database(item, conn.get("id"), conn.get("name") or item.name)
    return None


async def apply_answers(items: List[PrereqItem], answers: Any) -> List[str]:
    by_key = {i.key: i for i in items}
    problems: List[str] = []
    for a in answers if isinstance(answers, list) else []:
        if not isinstance(a, dict):
            continue
        item = by_key.get(str(a.get("key") or ""))
        action = str(a.get("action") or "").strip()
        if item is None or action not in ACTIONS:
            continue
        label = item.label or item.name or item.key
        if item.category == "integration" and action in ("vault", "text"):
            problems.append(f"{label}: choose a connector, or build it as code.")
            continue
        if item.category == "database" and action in ("vault", "text"):
            problems.append(f"{label}: choose a database connection, or connect one.")
            continue
        if action in ("connector", "code") and item.category != "integration":
            problems.append(f"{label}: only an integration can use a connector or be built as code.")
            continue
        if action == "database" and item.category != "database":
            problems.append(f"{label}: only a database need can use a database connection.")
            continue
        problem: Optional[str] = None
        if action == "vault":
            problem = await asyncio.to_thread(_settle_vault_answer, item, a.get("secret_id") or a.get("secret_name"))
        elif action == "text":
            if item.in_vault:
                problem = (f"{label}: type it into the vault instead — values for code are never passed as plain "
                           f"answers.")
            else:
                value = str(a.get("value") or a.get("text") or "").strip()[:MAX_TEXT]
                if not value:
                    problem = f"{label}: type an answer, or skip it."
                else:
                    item.status, item.value, item.auto = "answered", value, False
        elif action == "skip":
            item.status = "skipped"
            item.auto = False
            item.instruction = str(a.get("instruction") or item.alternative or "").strip()[:MAX_TEXT]
        elif action == "connector":
            problem = await _settle_connector(item, a.get("connector_id"))
        elif action == "code":
            item.status, item.connector_id, item.connector_name, item.auto = "code", "", "", False
        elif action == "database":
            problem = await asyncio.to_thread(_settle_database, item, a.get("connection_id"))
        elif action == "defer":
            if item.in_vault or item.category == "database":
                item.status, item.auto = "deferred", False
            else:
                problem = f"{label}: only a credential, URL or database can be added later."
        if problem:
            problems.append(problem)
    resolve.cascade(items)
    return problems


def finish_unanswered(items: List[PrereqItem]) -> None:
    resolve.settle_unattended(items)


async def settle_interactively(ctx: Any, items: List[PrereqItem], stage: str, title: str, subject: str) -> str:
    problems: List[str] = []
    for round_no in range(1, MAX_ROUNDS + 1):
        answer = await ask(ctx, items, stage, title, subject, problems=problems, round_no=round_no)
        if (answer or {}).get("choice") == "cancel":
            return "cancel"
        data = (answer or {}).get("data") or {}
        problems = await apply_answers(items, data.get("answers") if isinstance(data, dict) else None)
        if not problems and all(i.settled for i in items):
            break
        if not problems:
            break
    finish_unanswered(items)
    return "continue"
