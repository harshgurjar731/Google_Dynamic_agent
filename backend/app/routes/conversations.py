"""Reads and deletes conversations (the conversation store) for the caller's workspace."""
from typing import Any

from fastapi import APIRouter, Depends

from app.dependencies import get_ai_client
from app.services import conversation_service

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.get("")
async def list_conversations(client: Any = Depends(get_ai_client)) -> Any:
    return await conversation_service.list_conversations(client)


@router.get("/{conversation_id}")
async def get_conversation(conversation_id: str, client: Any = Depends(get_ai_client)) -> Any:
    return await conversation_service.get_conversation(client, conversation_id)


@router.get("/{conversation_id}/history")
async def get_conversation_history(conversation_id: str, client: Any = Depends(get_ai_client)) -> Any:
    return await conversation_service.get_conversation_history(client, conversation_id)


@router.delete("/{conversation_id}")
async def delete_conversation(conversation_id: str, client: Any = Depends(get_ai_client)) -> Any:
    return await conversation_service.delete_conversation(client, conversation_id)
