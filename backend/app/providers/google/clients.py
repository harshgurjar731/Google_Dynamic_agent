"""Per-context cached Google SDK clients.

Each workspace's calls use its own project and credentials without rebuilding
clients per call. Construction makes no network calls; failures surface on first
use and are mapped by ``errors.py``. gRPC clients are not fork-safe: the worker
child creates its own (it is a separate process). Evicted clients are closed so key
rotation does not leak channels.
"""
from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from typing import Any, Callable, Hashable, Tuple

from app.config import settings

logger = logging.getLogger(__name__)

_MAX = 64
_cache: "OrderedDict[Tuple[Hashable, ...], Any]" = OrderedDict()
_lock = threading.Lock()


def _close(client: Any) -> None:
    for attr in ("close",):
        fn = getattr(client, attr, None)
        if callable(fn):
            try:
                fn()
                return
            except Exception:
                pass
    transport = getattr(client, "transport", None)
    if transport is not None and callable(getattr(transport, "close", None)):
        try:
            transport.close()
        except Exception:
            pass


def _get(key: Tuple[Hashable, ...], build: Callable[[], Any]) -> Any:
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    client = build()
    with _lock:
        if key in _cache:  # another thread won the race
            _close(client)
            _cache.move_to_end(key)
            return _cache[key]
        _cache[key] = client
        while len(_cache) > _MAX:
            _, old = _cache.popitem(last=False)
            _close(old)
        return client


def evict(fingerprint: str) -> int:
    """Drop (and close) every client built for this credential fingerprint."""
    removed = 0
    with _lock:
        for key in [k for k in _cache if len(k) > 1 and k[1] == fingerprint]:
            _close(_cache.pop(key))
            removed += 1
    return removed


def clear() -> None:
    with _lock:
        while _cache:
            _, c = _cache.popitem()
            _close(c)


# --------------------------------------------------------------------------- factories
def _genai(ctx: Any, location: str, api_version: str = "v1") -> Any:
    from google import genai
    from google.genai import types

    return genai.Client(
        vertexai=True,
        project=ctx.project,
        location=location,
        credentials=ctx.credentials,
        http_options=types.HttpOptions(api_version=api_version),
    )


def genai(ctx: Any) -> Any:
    """Gemini on Vertex AI at GOOGLE_GENAI_LOCATION (global by default)."""
    return _get(("genai", ctx.fingerprint, ctx.project, ctx.genai_location), lambda: _genai(ctx, ctx.genai_location))


def genai_regional(ctx: Any) -> Any:
    """Same at GOOGLE_CLOUD_LOCATION (image models and embeddings, which the global endpoint does not serve)."""
    return _get(("genai_regional", ctx.fingerprint, ctx.project, ctx.location), lambda: _genai(ctx, ctx.location))


def genai_catalog(ctx: Any) -> Any:
    """GOOGLE_CLOUD_LOCATION on API v1beta1: the publisher model list exists only there (v1 answers 404)."""
    return _get(("genai_catalog", ctx.fingerprint, ctx.project, ctx.location), lambda: _genai(ctx, ctx.location, "v1beta1"))


def storage(ctx: Any) -> Any:
    def build() -> Any:
        from google.cloud import storage as gcs

        return gcs.Client(project=ctx.project, credentials=ctx.credentials)

    return _get(("storage", ctx.fingerprint, ctx.project), build)


def documentai(ctx: Any) -> Any:
    loc = settings.DOCAI_LOCATION or "us"

    def build() -> Any:
        from google.cloud import documentai as docai

        return docai.DocumentProcessorServiceClient(
            credentials=ctx.credentials,
            client_options={"api_endpoint": f"{loc}-documentai.googleapis.com"},
        )

    return _get(("documentai", ctx.fingerprint, loc), build)


def speech(ctx: Any) -> Any:
    loc = settings.SPEECH_LOCATION or ctx.location

    def build() -> Any:
        from google.cloud import speech_v2

        opts = None if loc == "global" else {"api_endpoint": f"{loc}-speech.googleapis.com"}
        return speech_v2.SpeechClient(credentials=ctx.credentials, client_options=opts)

    return _get(("speech", ctx.fingerprint, loc), build)


def modelarmor(ctx: Any) -> Any:
    loc = ctx.location

    def build() -> Any:
        from google.cloud import modelarmor_v1

        return modelarmor_v1.ModelArmorClient(
            credentials=ctx.credentials,
            client_options={"api_endpoint": f"modelarmor.{loc}.rep.googleapis.com"},
        )

    return _get(("modelarmor", ctx.fingerprint, loc), build)


def session(ctx: Any) -> Any:
    """AuthorizedSession for REST APIs (RAG Engine, Cloud Trace, Telemetry)."""

    def build() -> Any:
        from google.auth.transport.requests import AuthorizedSession

        s = AuthorizedSession(ctx.credentials)
        s.headers["x-goog-user-project"] = ctx.project
        return s

    return _get(("session", ctx.fingerprint, ctx.project), build)


def trace(ctx: Any) -> Any:
    def build() -> Any:
        from google.cloud import trace_v1

        return trace_v1.TraceServiceClient(credentials=ctx.credentials)

    return _get(("trace", ctx.fingerprint), build)


def logging_client(ctx: Any) -> Any:
    def build() -> Any:
        from google.cloud import logging as gcl

        return gcl.Client(project=ctx.project, credentials=ctx.credentials)

    return _get(("logging", ctx.fingerprint, ctx.project), build)
