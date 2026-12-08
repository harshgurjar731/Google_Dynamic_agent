"""Conversation store wrapper (``client.conversations.*``).

Every failure becomes ``ProviderAPIError("Failed to <op>: ...")`` (HTTP 502).
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from app.exceptions import ProviderAPIError

logger = logging.getLogger(__name__)


def _plain(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}))


def _fail(op: str, exc: Exception) -> ProviderAPIError:
    detail = getattr(exc, "message", None) or str(exc)
    response = getattr(exc, "response", None)
    if response is not None and getattr(response, "text", None):
        detail = f"{detail}: {response.text}"
    logger.error("Failed to %s: %s", op, detail)
    return ProviderAPIError(f"Failed to {op}: {detail}", 502)


def _summary(conv: Dict[str, Any]) -> Dict[str, Any]:
    created = conv.get("created_at")
    return {"id": conv.get("id"), "agent_id": conv.get("agent_id"), "model": conv.get("model"),
            "created_at": str(created) if created is not None else None}


async def list_conversations(client: Any) -> Dict[str, Any]:
    try:
        items = await client.conversations.list_async(page=0, page_size=100)
    except Exception as exc:  # noqa: BLE001
        raise _fail("list conversations", exc) from exc
    conversations = [_summary(_plain(c)) for c in items or []]
    return {"conversations": conversations, "count": len(conversations)}


async def get_conversation(client: Any, conversation_id: str) -> Dict[str, Any]:
    try:
        conv = _plain(await client.conversations.get_async(conversation_id))
    except Exception as exc:  # noqa: BLE001
        raise _fail("get conversation", exc) from exc
    return _summary(conv)


async def get_conversation_history(client: Any, conversation_id: str) -> Any:
    try:
        return await client.conversations.get_history_async(conversation_id)
    except Exception as exc:  # noqa: BLE001
        raise _fail("get conversation history", exc) from exc


async def delete_conversation(client: Any, conversation_id: str) -> Dict[str, Any]:
    try:
        await client.conversations.delete_async(conversation_id)
    except Exception as exc:  # noqa: BLE001
        raise _fail("delete conversation", exc) from exc
    return {"deleted": True, "conversation_id": conversation_id}


async def create_conversation(*_: Any, **__: Any) -> Dict[str, Any]:
    return {"message": "Conversations are started through POST /api/orchestrate."}
