"""Direct chat completions against a Gemini model or an agent, bypassing the orchestrator
(the Playground and the agent chat). ``content`` is typed ``Any`` so multimodal content
parts pass through unchanged; attachments are converted for the model in ``chat_service``."""
from typing import Any, Dict, List, Optional, Union

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.dependencies import get_ai_client
from app.services import chat_service

router = APIRouter(prefix="/chat", tags=["chat"])


class ChatMessage(BaseModel):
    role: str
    content: Any = None
    name: Optional[str] = None
    tool_call_id: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None


class ChatCompletionRequest(BaseModel):
    model: Optional[str] = None
    messages: List[ChatMessage]
    agent_id: Optional[str] = None
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    max_tokens: Optional[int] = None
    stream: Optional[bool] = None
    stop: Optional[Union[str, List[str]]] = None
    random_seed: Optional[int] = None
    tools: Optional[List[Dict[str, Any]]] = None
    tool_choice: Optional[Any] = None
    response_format: Optional[Dict[str, Any]] = None
    safe_prompt: bool = False
    parallel_tool_calls: Optional[bool] = None


def _payload(request: ChatCompletionRequest) -> Dict[str, Any]:
    data = request.model_dump(exclude_none=True)
    data["messages"] = [m.model_dump(exclude_none=True) for m in request.messages]
    return data


@router.post("/completions")
async def chat_completions(request: ChatCompletionRequest, client: Any = Depends(get_ai_client)) -> Any:
    return await chat_service.chat_completion(client, _payload(request))


@router.post("/stream")
async def chat_stream(request: ChatCompletionRequest, client: Any = Depends(get_ai_client)) -> StreamingResponse:
    return StreamingResponse(chat_service.stream_chat_completion(client, _payload(request)),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
