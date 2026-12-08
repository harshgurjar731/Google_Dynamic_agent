"""POST /execute/{tool_name}: run a stored tool or activity version.

A failure inside the tool is not an HTTP error: it comes back as an error
envelope in `result` with status 200. The failure statuses mean different
fixes — never built (404), awaiting approval (409), wrong arguments (422) —
and 428 is the vault handshake: the caller resolves the named secrets and
calls again.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas import ExecuteRequest, ExecuteResponse
from app.services.execution_service import execute_tool

router = APIRouter(tags=["execution"])

_STATUS_BY_REASON = {"not_found": 404, "not_registered": 409, "bad_arguments": 422}


@router.post("/execute/{tool_name}", response_model=ExecuteResponse)
def execute(tool_name: str, request: ExecuteRequest, db: Session = Depends(get_db)) -> ExecuteResponse:
    out = execute_tool(
        db, tool_name, request.arguments, version=request.version, secrets=request.secrets,
        secret_names=request.secret_names, vault=request.vault,
    )
    if out.get("reason") == "secrets_required":
        raise HTTPException(status_code=428, detail={"message": out.get("error"), "reason": "secrets_required",
                                                     "secrets": out.get("secrets") or []})
    if out.get("error") and "result" not in out:
        raise HTTPException(status_code=_STATUS_BY_REASON.get(out.get("reason"), 400), detail=out["error"])
    return ExecuteResponse(result=out.get("result"), tool_name=out.get("tool_name", tool_name),
                           version=out.get("version"))
