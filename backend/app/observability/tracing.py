"""OpenTelemetry tracing of every backend action, exported to Cloud Trace.

Each workspace's spans go out with that workspace's credentials and project
(``providers.google.tracing.exporter_for(ctx)``: OTLP/HTTP to ``TRACE_EXPORT_ENDPOINT``,
Google auth, ``x-goog-user-project``). String attributes over 1 KB (bodies, ``app.logs``)
are offloaded to Cloud Logging and replaced by a ``log:<insertId>`` pointer, because the
Cloud Trace v1 read API does not return span events and caps attribute sizes.

- One execution is one trace: ids derive from the execution id (``trace:<id>`` /
  ``root:<id>``), so the local engine and the Temporal worker produce the same trace.
- The provider is not installed globally: only explicitly bound clients produce spans,
  so the client that reads traces for the Logs page writes none.
- Private scopes (sign-in, admin) mark even SDK spans private and the exporter drops them.
- Setup and export failures are logged, never raised.
"""
from __future__ import annotations

import contextvars
import dataclasses
import functools
import hashlib
import json
import logging
import random
import re
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from opentelemetry import context as otel_context
from opentelemetry import trace as otel_trace
from opentelemetry.trace import INVALID_SPAN, Link, NonRecordingSpan, SpanContext, Status, StatusCode, TraceFlags

from app.config import settings

logger = logging.getLogger(__name__)

TRACER_NAME = "dynamic-agent-tools"
GEN_AI_WORKFLOW_NAME = "gen_ai.workflow.name"
WORKSPACE_ATTRIBUTE = "app.workspace_id"
PRIVATE_ATTRIBUTE = "app.private"
REDACTED = "[REDACTED]"
_FLUSH_MS = 5000

_SECRET_WORDS = re.compile(
    r"(^|_)(password|passwd|passphrase|pwd|secret|token|api_key|apikey|authorization|credentials?|private_key|cookie)(_|$)")

RULE_VERDICT = {"passed": "pass", "applied": "pass", "fixed": "fixed", "warned": "warn", "blocked": "fail"}
_VERDICT_VALUE = {"pass": 1.0, "fixed": 0.5, "warn": 0.5, "fail": 0.0}


# --------------------------------------------------------------------------- deterministic ids
def execution_trace_id(execution_id: str) -> int:
    return int.from_bytes(hashlib.sha256(f"trace:{execution_id}".encode("utf-8")).digest()[:16], "big")


def execution_root_span_id(execution_id: str) -> int:
    return int.from_bytes(hashlib.sha256(f"root:{execution_id}".encode("utf-8")).digest()[:8], "big")


def execution_trace_hex(execution_id: str) -> str:
    return format(execution_trace_id(execution_id), "032x")


def workflow_root_ids(execution_id: str) -> Tuple[int, int]:
    return execution_trace_id(execution_id), execution_root_span_id(execution_id)


def workflow_remote_parent(execution_id: str) -> SpanContext:
    """A sampled remote parent so worker step spans join the execution's trace."""
    trace_id, span_id = workflow_root_ids(execution_id)
    return SpanContext(trace_id=trace_id, span_id=span_id, is_remote=True,
                       trace_flags=TraceFlags(TraceFlags.SAMPLED))


_FORCED_IDS: contextvars.ContextVar[Optional[Dict[str, int]]] = contextvars.ContextVar("mdat_forced_ids", default=None)


class _IdGenerator:
    """Random ids, except the forced trace id and the root span's first span id."""

    def generate_trace_id(self) -> int:
        forced = _FORCED_IDS.get()
        if forced and forced.get("trace"):
            return forced["trace"]
        return random.getrandbits(128) or 1

    def generate_span_id(self) -> int:
        forced = _FORCED_IDS.get()
        if forced and forced.get("span"):
            sid = forced.pop("span")
            return sid
        return random.getrandbits(64) or 1

    def is_trace_id_random(self) -> bool:  # pragma: no cover - SDK hook
        return False


# --------------------------------------------------------------------------- private scopes and scrubbing
_PRIVATE: contextvars.ContextVar[bool] = contextvars.ContextVar("mdat_trace_private", default=False)


@contextmanager
def private() -> Iterator[None]:
    token = _PRIVATE.set(True)
    try:
        yield
    finally:
        _PRIVATE.reset(token)


def is_private() -> bool:
    return _PRIVATE.get()


def is_secret_field(name: Any) -> bool:
    key = re.sub(r"[^a-z0-9]+", "_", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name or "")).lower()).strip("_")
    return bool(_SECRET_WORDS.search(key))


def scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (REDACTED if is_secret_field(k) else scrub(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(v) for v in value]
    return value


# --------------------------------------------------------------------------- processors and exporter
_provider = None
_setup_lock = threading.Lock()
_component = "api"


_off_reason: Optional[str] = None


def enabled() -> bool:
    return bool(getattr(settings, "OBSERVABILITY_ENABLED", True)) and _provider is not None


def off_reason() -> Optional[str]:
    """Why tracing is not running, in words an operator can act on; None while it runs."""
    if enabled():
        return None
    if not getattr(settings, "OBSERVABILITY_ENABLED", True):
        return "OBSERVABILITY_ENABLED is false in the backend environment."
    return _off_reason or "The tracer has not started yet."


def _endpoint() -> str:
    return getattr(settings, "TRACE_EXPORT_ENDPOINT", "") or "https://telemetry.googleapis.com/v1/traces"


class _WorkspaceTagger:
    def on_start(self, span: Any, parent_context: Any = None) -> None:
        try:
            if is_private():
                span.set_attribute(PRIVATE_ATTRIBUTE, True)
                return
            from app.auth.context import current_principal, current_workspace_id

            ws = current_workspace_id()
            if ws:
                span.set_attribute(WORKSPACE_ATTRIBUTE, ws)
            p = current_principal()
            if p is not None:
                span.set_attribute("enduser.id", f"{p.kind}:{p.id}")
        except Exception:  # noqa: BLE001
            pass

    def on_end(self, span: Any) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True

    def _on_ending(self, span: Any) -> None:  # SDK >= 1.3x hook
        pass


class _ModelCallSteps:
    """Spans the instrumented client opens (not app spans) become progress steps of kind "model"."""

    def __init__(self) -> None:
        self._handles: Dict[int, Any] = {}
        self._lock = threading.Lock()

    def on_start(self, span: Any, parent_context: Any = None) -> None:
        try:
            attrs = span.attributes or {}
            if "app.kind" in attrs or "gen_ai.operation.name" not in attrs:
                return
            from app import progress

            handle = progress.step_begin("model", span.name)
            if handle is not None:
                with self._lock:
                    self._handles[span.context.span_id] = handle
        except Exception:  # noqa: BLE001
            pass

    def on_end(self, span: Any) -> None:
        with self._lock:
            handle = self._handles.pop(span.context.span_id, None)
        if handle is None:
            return
        try:
            from app import progress

            err = None
            if span.status is not None and span.status.status_code == StatusCode.ERROR:
                err = span.status.description or "failed"
            progress.step_end(handle, err)
        except Exception:  # noqa: BLE001
            pass

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True

    def _on_ending(self, span: Any) -> None:
        pass


class _WorkspaceRoutingExporter:
    """Drops private spans; groups the rest by the workspace's credentials; one exporter per key."""

    def __init__(self) -> None:
        self._exporters: Dict[str, Tuple[Any, Any]] = {}
        self._lock = threading.Lock()

    def _ctx_for(self, ws: Optional[str]) -> Any:
        from app.providers import context as pctx

        if ws:
            try:
                return pctx.context_for_workspace(ws)
            except Exception:  # noqa: BLE001 - fall back to the platform project
                pass
        return pctx.platform_context()

    def _exporter(self, ctx: Any) -> Any:
        key = getattr(ctx, "fingerprint", "") or getattr(ctx, "project", "") or "platform"
        with self._lock:
            hit = self._exporters.get(key)
            if hit is not None:
                return hit[0]
        from app.providers.google import tracing as gtracing

        exp = gtracing.exporter_for(ctx)
        with self._lock:
            self._exporters[key] = (exp, ctx)
        return exp

    def _prepare(self, span: Any, ctx: Any) -> Any:
        from app.providers.google import tracing as gtracing

        attrs = dict(span.attributes or {})
        changed = False
        redact = bool(getattr(settings, "OBSERVABILITY_REDACT", True))
        for k, v in list(attrs.items()):
            if redact and is_secret_field(k.rsplit(".", 1)[-1]) and v != REDACTED:
                attrs[k] = REDACTED
                changed = True
                continue
            if isinstance(v, str) and gtracing.needs_offload(v) and not v.startswith("log:"):
                try:
                    trace_hex = format(span.context.trace_id, "032x")
                    span_hex = format(span.context.span_id, "016x")
                    attrs[k] = gtracing.offload_attribute(ctx, trace_hex, span_hex, k, v)
                    changed = True
                except Exception as exc:  # noqa: BLE001 - keep the (truncated) value
                    logger.debug("attribute %s not offloaded: %s", k, exc)
        if not changed:
            return span
        from opentelemetry.sdk.trace import ReadableSpan

        return ReadableSpan(name=span.name, context=span.context, parent=span.parent, resource=span.resource,
                            attributes=attrs, events=span.events, links=span.links, kind=span.kind,
                            status=span.status, start_time=span.start_time, end_time=span.end_time,
                            instrumentation_scope=span.instrumentation_scope)

    def export(self, spans: Sequence[Any]) -> Any:
        from opentelemetry.sdk.trace.export import SpanExportResult

        groups: Dict[Optional[str], List[Any]] = defaultdict(list)
        for s in spans:
            attrs = s.attributes or {}
            if attrs.get(PRIVATE_ATTRIBUTE):
                continue
            groups[attrs.get(WORKSPACE_ATTRIBUTE)].append(s)
        result = SpanExportResult.SUCCESS
        for ws, batch in groups.items():
            try:
                ctx = self._ctx_for(ws)
                exp = self._exporter(ctx)
                prepared = [self._prepare(s, ctx) for s in batch]
                if exp.export(prepared) != SpanExportResult.SUCCESS:
                    result = SpanExportResult.FAILURE
            except Exception as exc:  # noqa: BLE001
                logger.warning("Trace export for workspace %s failed: %s", ws or "platform", exc)
                result = SpanExportResult.FAILURE
        return result

    def shutdown(self) -> None:
        with self._lock:
            exporters = [e for e, _ in self._exporters.values()]
        for e in exporters:
            try:
                e.shutdown()
            except Exception:  # noqa: BLE001
                pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        with self._lock:
            exporters = [e for e, _ in self._exporters.values()]
        ok = True
        for e in exporters:
            try:
                flush = getattr(e, "force_flush", None)
                if callable(flush):
                    ok = bool(flush(timeout_millis)) and ok
            except Exception:  # noqa: BLE001
                ok = False
        return ok


def setup(component: str = "api") -> bool:
    """Idempotent; never raises. Needs ``OBSERVABILITY_ENABLED`` and platform credentials."""
    global _provider, _component, _off_reason
    if not getattr(settings, "OBSERVABILITY_ENABLED", True):
        _off_reason = "OBSERVABILITY_ENABLED is false in the backend environment."
        return False
    with _setup_lock:
        if _provider is not None:
            return True
        try:
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            from app.providers import context as pctx

            ctx = pctx.platform_context()
            if not getattr(ctx, "project", None):
                logger.info("Tracing is off: no platform Google Cloud project")
                _off_reason = ("No Google Cloud project is configured for the platform "
                               "(GOOGLE_CLOUD_PROJECT is empty).")
                return False
            _component = component
            resource = Resource.create({
                "service.name": settings.OBSERVABILITY_SERVICE_NAME or TRACER_NAME,
                "service.namespace": "mdat",
                "deployment.environment": settings.OBSERVABILITY_ENVIRONMENT or "development",
                "app.component": component,
            })
            provider = TracerProvider(resource=resource, id_generator=_IdGenerator())
            provider.add_span_processor(_WorkspaceTagger())
            provider.add_span_processor(BatchSpanProcessor(_WorkspaceRoutingExporter(), schedule_delay_millis=2000))
            provider.add_span_processor(_ModelCallSteps())
            _provider = provider
            _install_log_capture()
            _off_reason = None
            logger.info("Tracing to %s (component %s)", _endpoint(), component)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Tracing is off: %s", exc)
            _off_reason = f"The tracer failed to start: {type(exc).__name__}: {exc}"[:300]
            _provider = None
            return False


def shutdown() -> None:
    global _provider
    p = _provider
    if p is None:
        return
    try:
        p.force_flush(_FLUSH_MS)
        p.shutdown()
    except Exception as exc:  # noqa: BLE001
        logger.debug("tracing shutdown: %s", exc)
    _provider = None


def flush() -> None:
    p = _provider
    if p is None:
        return
    try:
        p.force_flush(_FLUSH_MS)
    except Exception as exc:  # noqa: BLE001
        logger.debug("tracing flush: %s", exc)


def tracer() -> Any:
    if _provider is None:
        return otel_trace.NoOpTracer()
    return _provider.get_tracer(TRACER_NAME)


# --------------------------------------------------------------------------- attributes
def _max_chars() -> int:
    return int(getattr(settings, "OBSERVABILITY_MAX_ATTR_CHARS", 16000) or 16000)


def _truncate(text: str) -> str:
    limit = _max_chars()
    if len(text) <= limit:
        return text
    return text[:limit] + f"… [truncated {len(text) - limit} chars]"


def encode(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        return _truncate(value)
    if isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
        return [_truncate(v) for v in list(value)[:100]]
    try:
        if hasattr(value, "model_dump"):
            value = value.model_dump()
        elif dataclasses.is_dataclass(value) and not isinstance(value, type):
            value = dataclasses.asdict(value)
        text = json.dumps(value, default=str, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        text = str(value)
    return _truncate(text)


def set_attrs(span: Any, attrs: Optional[Dict[str, Any]]) -> None:
    if span is None or not attrs:
        return
    try:
        if not span.is_recording():
            return
        for k, v in attrs.items():
            enc = encode(v)
            if enc is not None:
                span.set_attribute(k, enc)
    except Exception:  # noqa: BLE001
        pass


def mark_error(span: Any, error: Any, error_type: Optional[str] = None) -> None:
    if span is None:
        return
    try:
        if not span.is_recording():
            return
        text = str(error) if error is not None else "error"
        span.set_status(Status(StatusCode.ERROR, text[:500]))
        span.set_attribute("error.type", error_type or (type(error).__name__ if isinstance(error, BaseException)
                                                         else "error"))
        span.set_attribute("app.error", _truncate(text))
        if isinstance(error, BaseException):
            span.record_exception(error)
    except Exception:  # noqa: BLE001
        pass


def current_span() -> Any:
    return otel_trace.get_current_span()


def annotate(attrs: Dict[str, Any]) -> None:
    set_attrs(current_span(), attrs)


def current_trace_id() -> Optional[str]:
    ctx = current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


# --------------------------------------------------------------------------- log capture
_LOGS: contextvars.ContextVar[Optional[List[str]]] = contextvars.ContextVar("mdat_span_logs", default=None)


def _max_log_lines() -> int:
    return int(getattr(settings, "OBSERVABILITY_MAX_LOG_LINES", 200) or 200)


class _SpanLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        buf = _LOGS.get()
        if buf is None or len(buf) >= _max_log_lines():
            return
        try:
            stamp = time.strftime("%H:%M:%S", time.localtime(record.created))
            buf.append(f"{stamp} {record.levelname} {record.name}: {record.getMessage()}"[:2000])
        except Exception:  # noqa: BLE001
            pass


_log_handler_installed = False


def _install_log_capture() -> None:
    global _log_handler_installed
    if _log_handler_installed:
        return
    logging.getLogger().addHandler(_SpanLogHandler(level=logging.INFO))
    _log_handler_installed = True


def begin_logs() -> Tuple[contextvars.Token, List[str]]:
    buf: List[str] = []
    return _LOGS.set(buf), buf


def finish_logs(target: Any, handle: Optional[Tuple[contextvars.Token, List[str]]]) -> None:
    if handle is None:
        return
    token, buf = handle
    try:
        _LOGS.reset(token)
    except ValueError:
        _LOGS.set(None)
    if buf:
        set_attrs(target, {"app.logs": "\n".join(buf)})


# --------------------------------------------------------------------------- spans
@contextmanager
def _span(name: str, kind: str, attrs: Optional[Dict[str, Any]] = None, root: bool = False,
          parent: Optional[SpanContext] = None, forced_ids: Optional[Tuple[int, int]] = None,
          link_current: bool = False, capture_logs: bool = True, record_errors: bool = True,
          start_time: Optional[int] = None) -> Iterator[Any]:
    if _provider is None or is_private():
        yield INVALID_SPAN
        return
    links = []
    current = otel_trace.get_current_span().get_span_context()
    if link_current and current.is_valid:
        links.append(Link(current, {"app.link": "started_by"}))
    if parent is not None:
        ctx = otel_trace.set_span_in_context(NonRecordingSpan(parent))
    elif root:
        ctx = otel_context.Context()
    else:
        ctx = None
    forced_token = None
    if forced_ids:
        forced_token = _FORCED_IDS.set({"trace": forced_ids[0], "span": forced_ids[1]})
    try:
        span = tracer().start_span(name, context=ctx, links=links, start_time=start_time,
                                   attributes={"app.kind": kind, "app.component": _component})
    finally:
        if forced_token is not None:
            _FORCED_IDS.reset(forced_token)
    set_attrs(span, attrs)
    logs = begin_logs() if capture_logs else None
    try:
        with otel_trace.use_span(span, end_on_exit=False, record_exception=False, set_status_on_exception=False):
            yield span
    except BaseException as exc:
        if record_errors and not isinstance(exc, GeneratorExit):
            mark_error(span, exc)
        raise
    finally:
        finish_logs(span, logs)
        span.end()


@contextmanager
def span(name: str, kind: str = "internal", **kw: Any) -> Iterator[Any]:
    handle = None
    if kind in ("tool", "step"):
        try:
            from app import progress

            handle = progress.step_begin(kind, name)
        except Exception:  # noqa: BLE001
            handle = None
    try:
        with _span(name, kind, **kw) as s:
            yield s
    except BaseException as exc:
        if handle is not None:
            from app import progress

            progress.step_end(handle, str(exc) or type(exc).__name__)
            handle = None
        raise
    finally:
        if handle is not None:
            from app import progress

            progress.step_end(handle)


def start_detached(name: str, kind: str, attrs: Optional[Dict[str, Any]] = None, parent_span: Any = None) -> Any:
    """A span that is never made current; the caller ends it."""
    if _provider is None or is_private():
        return INVALID_SPAN
    ctx = otel_trace.set_span_in_context(parent_span) if parent_span is not None else None
    s = tracer().start_span(name, context=ctx, attributes={"app.kind": kind, "app.component": _component})
    set_attrs(s, attrs)
    return s


def event_span(name: str, kind: str = "event", attrs: Optional[Dict[str, Any]] = None, error: Any = None) -> None:
    """A zero-length span under the current one."""
    if _provider is None or is_private():
        return
    now = time.time_ns()
    s = tracer().start_span(name, start_time=now, attributes={"app.kind": kind, "app.component": _component})
    set_attrs(s, attrs)
    if error:
        mark_error(s, error, error_type="rule_failed" if kind == "rule" else None)
    s.end(end_time=now)


# --------------------------------------------------------------------------- rule verdicts
_TALLY: contextvars.ContextVar[Optional[Dict[str, int]]] = contextvars.ContextVar("mdat_rule_tally", default=None)


@contextmanager
def rule_tally() -> Iterator[Dict[str, int]]:
    tally: Dict[str, int] = {"pass": 0, "fixed": 0, "warn": 0, "fail": 0}
    token = _TALLY.set(tally)
    try:
        yield tally
    finally:
        _TALLY.reset(token)


def tally_attrs(tally: Optional[Dict[str, int]]) -> Dict[str, Any]:
    if not tally:
        return {}
    total = sum(tally.values())
    out: Dict[str, Any] = {f"app.rules.{k}": v for k, v in tally.items()}
    out["app.rules.evaluated"] = total
    return out


def record_rule_outcome(event: Dict[str, Any]) -> None:
    try:
        outcome = str(event.get("outcome") or event.get("status") or "").lower()
        verdict = RULE_VERDICT.get(outcome)
        if verdict is None:
            return
        tally = _TALLY.get()
        if tally is not None:
            tally[verdict] = tally.get(verdict, 0) + 1
        name = event.get("rule_name") or event.get("name") or event.get("rule") or event.get("rule_id") or "rule"
        attrs = {
            "gen_ai.operation.name": "evaluate",
            "gen_ai.evaluation.name": str(name),
            "gen_ai.evaluation.score.label": verdict,
            "gen_ai.evaluation.score.value": _VERDICT_VALUE[verdict],
            "app.rule.id": event.get("rule_id"),
            "app.rule.name": str(name),
            "app.rule.outcome": outcome,
            "app.rule.category": event.get("category"),
            "app.rule.scope": event.get("scope"),
            "app.rule.message": event.get("message") or event.get("detail"),
        }
        event_span(f"rule {name}", "rule", {k: v for k, v in attrs.items() if v is not None},
                   error=(event.get("message") or "rule blocked") if verdict == "fail" else None)
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- Temporal
def temporal_activity_info() -> Optional[Dict[str, Any]]:
    try:
        from temporalio import activity

        info = activity.info()
    except Exception:  # noqa: BLE001 - outside an activity
        return None
    return {"execution_id": info.workflow_id, "workflow_type": info.workflow_type,
            "activity_type": info.activity_type, "activity_id": info.activity_id, "attempt": info.attempt,
            "run_id": info.workflow_run_id}


# --------------------------------------------------------------------------- AI client instrumentation
_INSTRUMENTED = {
    "chat": ("complete", "complete_async", "stream"),
    "agents": ("complete", "create", "update"),
    "conversations": ("start", "append", "start_stream", "append_stream"),
    "embeddings": ("create",),
    "ocr": ("process",),
    "audio": ("transcribe",),
}
_OPERATIONS = {"chat": "chat", "agents": "invoke_agent", "conversations": "invoke_agent", "embeddings": "embeddings",
               "ocr": "ocr", "audio": "transcription"}


def _usage_attrs(result: Any) -> Dict[str, Any]:
    usage = getattr(result, "usage", None)
    if usage is None and isinstance(result, dict):
        usage = result.get("usage")
    if usage is None:
        return {}
    get = (lambda k: usage.get(k)) if isinstance(usage, dict) else (lambda k: getattr(usage, k, None))
    out = {"gen_ai.usage.input_tokens": get("prompt_tokens") or get("input_tokens"),
           "gen_ai.usage.output_tokens": get("completion_tokens") or get("output_tokens")}
    return {k: v for k, v in out.items() if isinstance(v, int)}


def _wrap(group: str, method: str, fn: Any) -> Any:
    operation = _OPERATIONS.get(group, group)

    def _attrs(args: Tuple[Any, ...], kwargs: Dict[str, Any]) -> Dict[str, Any]:
        model = kwargs.get("model") or (kwargs.get("agent_id") if group in ("agents", "conversations") else None)
        if not model and args and isinstance(args[0], str):
            model = args[0]
        return {"gen_ai.operation.name": operation, "gen_ai.system": "vertex_ai",
                "gen_ai.request.model": str(model) if model else None, "gen_ai.request.method": f"{group}.{method}"}

    def _start(args, kwargs):
        attrs = {k: v for k, v in _attrs(args, kwargs).items() if v is not None}
        label = attrs.get("gen_ai.request.model") or group
        return tracer().start_span(f"{operation} {label}", attributes=attrs)

    if _is_coroutine(fn):
        @functools.wraps(fn)
        async def wrapped_async(*args, **kwargs):
            if _provider is None or is_private():
                return await fn(*args, **kwargs)
            s = _start(args, kwargs)
            try:
                with otel_trace.use_span(s, end_on_exit=False, record_exception=False, set_status_on_exception=False):
                    result = await fn(*args, **kwargs)
                set_attrs(s, _usage_attrs(result))
                return result
            except BaseException as exc:
                mark_error(s, exc)
                raise
            finally:
                s.end()
        return wrapped_async

    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        if _provider is None or is_private():
            return fn(*args, **kwargs)
        s = _start(args, kwargs)
        try:
            with otel_trace.use_span(s, end_on_exit=False, record_exception=False, set_status_on_exception=False):
                result = fn(*args, **kwargs)
            set_attrs(s, _usage_attrs(result))
            return result
        except BaseException as exc:
            mark_error(s, exc)
            raise
        finally:
            s.end()
    return wrapped


def _is_coroutine(fn: Any) -> bool:
    import inspect

    return inspect.iscoroutinefunction(fn)


def instrument_client(client: Any) -> Any:
    """Wrap the AI client's model calls in ``gen_ai.*`` spans (instance attributes)."""
    if client is None or getattr(client, "_mdat_instrumented", False):
        return client
    for group, methods in _INSTRUMENTED.items():
        ns = getattr(client, group, None)
        if ns is None:
            continue
        for m in methods:
            fn = getattr(ns, m, None)
            if callable(fn):
                try:
                    setattr(ns, m, _wrap(group, m, fn))
                except Exception:  # noqa: BLE001
                    pass
    try:
        client._mdat_instrumented = True
    except Exception:  # noqa: BLE001
        pass
    return client
