"""Google-side trace export: an OTLP exporter authenticated with a workspace's
credentials and project (Telemetry API -> Cloud Trace), and offloading of large span
attributes to Cloud Logging.

``observability/tracing.py`` owns spans, redaction and processors; this module only
builds the Google pieces. ``TRACE_EXPORT=cloudtrace`` (env/settings) switches to the
Cloud Trace exporter for projects without the Telemetry API; it is optional
(``opentelemetry-exporter-gcp-trace``) and imported only then.
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Dict

from app.config import settings

logger = logging.getLogger(__name__)

OFFLOAD_BYTES = 1024
LOG_NAME = "mdat-spans"


def _mode() -> str:
    return str(getattr(settings, "TRACE_EXPORT", "otlp") or "otlp").lower()


def exporter_for(ctx: Any) -> Any:
    """A SpanExporter that writes to the workspace's project."""
    if _mode() == "cloudtrace":
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter  # type: ignore

            return CloudTraceSpanExporter(project_id=ctx.project, credentials=ctx.credentials)
        except ImportError:
            logger.warning("TRACE_EXPORT=cloudtrace but opentelemetry-exporter-gcp-trace is not installed; using OTLP")
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    from app.providers.google import clients

    return OTLPSpanExporter(
        endpoint=settings.TRACE_EXPORT_ENDPOINT,
        session=clients.session(ctx),
        headers={"x-goog-user-project": ctx.project},
    )


def resource_for(ctx: Any, service_name: str | None = None) -> Any:
    from opentelemetry.sdk.resources import Resource

    return Resource.create({
        "service.name": service_name or settings.OBSERVABILITY_SERVICE_NAME,
        "deployment.environment": settings.OBSERVABILITY_ENVIRONMENT,
        "gcp.project_id": ctx.project,
    })


def needs_offload(value: Any) -> bool:
    if value is None:
        return False
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return len(text.encode("utf-8")) > OFFLOAD_BYTES


def offload_attribute(ctx: Any, trace_id: str, span_id: str, key: str, value: Any) -> str:
    """Write ``{key, value}`` to Cloud Logging, correlated to the span; returns ``log:<insertId>``."""
    from app.providers.google import clients

    insert_id = uuid.uuid4().hex
    logger_ = clients.logging_client(ctx).logger(LOG_NAME)
    payload: Dict[str, Any] = {"key": key, "value": value if isinstance(value, (str, int, float, bool, dict, list)) else str(value)}
    logger_.log_struct(
        payload,
        insert_id=insert_id,
        trace=f"projects/{ctx.project}/traces/{trace_id}",
        span_id=span_id,
        severity="INFO",
        labels={"mdat_attribute": key[:63]},
    )
    return f"log:{insert_id}"
