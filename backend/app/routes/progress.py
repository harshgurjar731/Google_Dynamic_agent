"""``GET /api/ops/{op_id}/events``: an SSE stream of the live progress of a request the
browser tagged with an ``X-Op-Id`` header. Events replay from ``after`` (or a larger
``Last-Event-ID``) and then follow live; opening the stream before the request arrives
is allowed. ``X-Accel-Buffering: no`` stops proxies buffering the stream."""
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.progress.tracker import registry

router = APIRouter(tags=["progress"])


@router.get("/ops/{op_id}/events")
async def stream_op_events(op_id: str, after: int = Query(0, ge=0),
                           last_event_id: Optional[str] = Header(default=None)) -> StreamingResponse:
    if not registry.valid(op_id):
        raise HTTPException(status_code=400, detail="Invalid op id.")
    try:
        resume = int(last_event_id) if last_event_id else 0
    except ValueError:
        resume = 0
    start = max(after, resume)
    return StreamingResponse(registry.stream(op_id, start), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                                      "Connection": "keep-alive"})
