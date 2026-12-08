"""Domain exceptions and the FastAPI handlers that turn them into JSON errors with the
shape ``{"error": <code>, "message": ...}``.

FastAPI's ``HTTPException`` and the auth handlers in main.py use ``detail``
instead; the frontends read both. Any uncaught ``providers.errors.ProviderError``
becomes a ``ProviderAPIError`` response with the same status (4xx kept, others 502,
unreachable 503).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


class ProviderAPIError(Exception):
    def __init__(self, message: str, status_code: int = 502, details: Optional[Dict[str, Any]] = None) -> None:
        self.message = message
        self.status_code = int(status_code)
        self.details = details
        super().__init__(message)


class AgentNotFoundError(Exception):
    def __init__(self, agent_id: str) -> None:
        self.agent_id = agent_id
        self.message = f"Agent '{agent_id}' not found"
        super().__init__(self.message)


class ConversationNotFoundError(Exception):
    def __init__(self, conversation_id: str) -> None:
        self.conversation_id = conversation_id
        self.message = f"Conversation '{conversation_id}' not found"
        super().__init__(self.message)


class ToolServiceError(Exception):
    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class WorkflowError(Exception):
    def __init__(self, message: str, workflow_id: str = "") -> None:
        self.message = message
        self.workflow_id = workflow_id
        super().__init__(message)


def provider_status(err: Any) -> int:
    """HTTP status for a ProviderError: 4xx kept, unreachable 503, anything else 502."""
    status = int(getattr(err, "status", 502) or 502)
    if 400 <= status < 500:
        return status
    if status == 503 or getattr(err, "code", "") == "unavailable":
        return 503
    return 502


async def provider_api_error_handler(request: Request, exc: ProviderAPIError) -> JSONResponse:
    logger.error("Provider API error (%s): %s", exc.status_code, exc.message)
    return JSONResponse(status_code=exc.status_code, content={"error": "provider_api_error", "message": exc.message, "details": exc.details})


async def provider_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Uncaught ``providers.errors.ProviderError`` -> ProviderAPIError response."""
    err = ProviderAPIError(getattr(exc, "message", None) or str(exc), provider_status(exc), getattr(exc, "details", None) or None)
    return await provider_api_error_handler(request, err)


async def agent_not_found_handler(request: Request, exc: AgentNotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"error": "not_found", "message": exc.message})


async def conversation_not_found_handler(request: Request, exc: ConversationNotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"error": "not_found", "message": exc.message})


async def tool_service_error_handler(request: Request, exc: ToolServiceError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"error": "tool_service_error", "message": exc.message})


async def workflow_error_handler(request: Request, exc: WorkflowError) -> JSONResponse:
    return JSONResponse(status_code=500, content={"error": "workflow_error", "message": exc.message})


async def generic_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    return JSONResponse(status_code=500, content={"error": "internal_server_error", "message": "An unexpected error occurred. Please try again later."})
