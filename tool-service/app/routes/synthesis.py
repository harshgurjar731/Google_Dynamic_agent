"""Synthesis API: the asynchronous job API (submit, status, SSE events) and the
legacy blocking POST /synthesize.

Identical specs join the existing job. The 150 s blocking wait stays below the
backend's 180 s HTTP timeout, so the caller gets a job id instead of a timeout.
"""
import asyncio
import json
from typing import Any, AsyncIterator, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse

from app.config import settings
from app.schemas import JobResponse, SynthesizeRequest, SynthesizeResponse
from app.synthesis.jobs import TERMINAL, get_manager
from app.synthesis.spec import SynthesisSpec

router = APIRouter(tags=["synthesis"])

_POLL_SECONDS = 0.5
_KEEPALIVE_POLLS = 30


def _spec(request: SynthesizeRequest) -> SynthesisSpec:
    return SynthesisSpec.from_request(**request.model_dump())


def _response(result: dict[str, Any]) -> dict[str, Any]:
    fields = SynthesizeResponse.model_fields
    out = {k: v for k, v in result.items() if k in fields and v is not None}
    if "version" in out:
        out["version"] = str(out["version"])
    out.setdefault("status", "failed")
    out.setdefault("tool_name", result.get("tool_name") or "")
    return SynthesizeResponse(**out).model_dump(exclude_none=True)


def _state(status: str) -> str:
    return "done" if status in TERMINAL else status


@router.post("/synthesis/jobs", status_code=202, response_model=JobResponse)
def submit_job(request: SynthesizeRequest) -> JobResponse:
    spec = _spec(request)
    job_id, joined = get_manager().submit(spec)
    info = get_manager().get(job_id) or {}
    return JobResponse(job_id=job_id, status=info.get("status", "queued"), tool_name=spec.name,
                       purpose=spec.purpose, joined_existing=joined)


@router.get("/synthesis/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    info = get_manager().get(job_id)
    if info is None:
        raise HTTPException(status_code=404, detail="Job not found")
    body = JobResponse(job_id=info["job_id"], status=info["status"], tool_name=info.get("name") or "",
                       purpose=info.get("purpose") or "tool", result=info.get("result"),
                       events=info.get("events") or []).model_dump()
    body["state"] = _state(info["status"])
    return body


@router.get("/synthesis/jobs/{job_id}/events")
async def job_events(job_id: str, since: int = Query(0, ge=0)) -> StreamingResponse:
    manager = get_manager()
    if manager.get(job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def stream() -> AsyncIterator[str]:
        cursor = since
        idle = 0
        while True:
            events, done = manager.events(job_id, cursor)
            for event in events:
                cursor = max(cursor, int(event.get("seq", cursor)))
                yield f"id: {event.get('seq')}\nevent: progress\ndata: {json.dumps(event, default=str)}\n\n"
            if events:
                idle = 0
            if done and not events:
                info = manager.get(job_id) or {}
                yield f"event: result\ndata: {json.dumps(info.get('result') or {}, default=str)}\n\n"
                return
            idle += 1
            if idle % _KEEPALIVE_POLLS == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(_POLL_SECONDS)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/synthesize")
async def synthesize(request: SynthesizeRequest) -> Any:
    spec = _spec(request)
    manager = get_manager()
    job_id, _joined = manager.submit(spec)
    info: Optional[dict[str, Any]] = await asyncio.to_thread(manager.wait, job_id, settings.SYNTHESIZE_WAIT_SECONDS)
    if not info or not info.get("done"):
        return JSONResponse(status_code=202, content={
            "status": "running", "tool_name": spec.name, "purpose": spec.purpose, "job_id": job_id,
            "message": f"Still building — poll /synthesis/jobs/{job_id}",
        })
    body = _response(info.get("result") or {"status": info.get("status"), "tool_name": spec.name})
    body["job_id"] = job_id
    return body
