"""Live progress for ordinary requests: deploy, ingest, test, validate, clean up.

A request tagged with an ``X-Op-Id`` header publishes what it is doing (stages,
pipeline layers, model calls, log lines); the browser follows it at
``GET /api/ops/{id}/events`` (SSE). Outside a tagged request every function does
nothing, so code can report progress unconditionally.
"""
from app.progress.tracker import (  # noqa: F401
    current,
    detach,
    note,
    part,
    pipeline_event,
    registry,
    report,
    stage,
    step_begin,
    step_end,
)
