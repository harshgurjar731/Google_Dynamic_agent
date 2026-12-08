"""The one place the Tool Service talks to Gemini (Vertex AI).

Handles timeouts, rate limits with jittered backoff, a rejected reasoning effort,
the fallback model, hedging slow models, and extracting answer text from thinking
responses. ``complete`` never raises a raw transport error: when no model answers it
raises ``LLMUnavailable`` so callers can turn the failure into a result.

Timeouts are not retried on the same model (three 5-minute waits once used up a
build before the fallback was tried). Backoff is ``2^attempt + uniform(0, 1)`` s.
Thinking: Gemini 2.5 takes ``thinking_budget``; Gemini 3.x/4 take
``thinking_level``; the two are never sent together.
"""
from __future__ import annotations

import concurrent.futures
import json
import logging
import random
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings
from app.llm import speed
from app.llm.routes import ModelRoute, other_model, route_for

logger = logging.getLogger(__name__)

_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=16, thread_name_prefix="llm")

BUDGETS = {"none": 0, "low": 1024, "medium": 8192, "high": 24576}
LEVELS = {"none": "MINIMAL", "minimal": "MINIMAL", "low": "LOW", "medium": "MEDIUM", "high": "HIGH", "xhigh": "XHIGH"}
# Models that do not accept the minimal level (they always think): "none" maps to LOW.
_NO_MINIMAL = ("gemini-4", "gemini-3-pro", "gemini-3.5-pro", "gemini-3.8-pro")


class LLMUnavailable(Exception):
    """No model on the route answered."""


# --------------------------------------------------------------------------- classification
def _text_of(exc: BaseException) -> str:
    return f"{type(exc).__name__} {getattr(exc, 'code', '')} {getattr(exc, 'status', '')} {exc}".lower()


def _is_timeout(exc: BaseException) -> bool:
    t = _text_of(exc)
    return "timed out" in t or "timeout" in t or "deadline_exceeded" in t or "deadline exceeded" in t


def _is_retryable(exc: BaseException) -> bool:
    if _is_timeout(exc):
        return False
    t = _text_of(exc)
    markers = ("429", "rate limit", "resource_exhausted", "resource exhausted", "500", "502", "503", "504",
               "unavailable", "connection", "temporarily", "internal error")
    return any(m in t for m in markers)


def _rejects_effort(exc: BaseException) -> bool:
    t = _text_of(exc)
    if not ("reasoning_effort" in t or "thinking" in t):
        return False
    return any(m in t for m in ("not supported", "not enabled", "invalid", "unsupported"))


# --------------------------------------------------------------------------- text helpers
def extract_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for c in content:
            ctype = c.get("type") if isinstance(c, dict) else getattr(c, "type", None)
            if ctype == "thinking":
                continue
            text = c.get("text") if isinstance(c, dict) else getattr(c, "text", None)
            if text:
                out.append(text)
        return "".join(out)
    return str(content)


_FENCE = re.compile(r"```[a-zA-Z0-9_+-]*\n(.*?)```", re.S)


def strip_fences(text: str) -> str:
    s = (text or "").strip()
    whole = re.fullmatch(r"```[a-zA-Z0-9_+-]*\n(.*?)\n?```", s, re.S)
    if whole:
        return whole.group(1)
    blocks = _FENCE.findall(s)
    if blocks:
        return max(blocks, key=len)
    if "```" in s:
        return "\n".join(line for line in s.splitlines() if not line.strip().startswith("```"))
    return s


# --------------------------------------------------------------------------- Gemini call
def _client():
    from app.llm import google_genai

    return google_genai.client()


def _thinking_mode(model: str) -> str:
    return "budget" if (model or "").startswith("gemini-2") else "level"


def _thinking(model: str, effort: Optional[str]) -> Any:
    from google.genai import types

    if not effort:
        return None
    effort = effort.lower()
    if _thinking_mode(model) == "budget":
        return types.ThinkingConfig(thinking_budget=BUDGETS.get(effort, BUDGETS["medium"]), include_thoughts=False)
    level = LEVELS.get(effort, "MEDIUM")
    if level == "MINIMAL" and any((model or "").startswith(p) for p in _NO_MINIMAL):
        level = "LOW"
    return types.ThinkingConfig(thinking_level=level, include_thoughts=False)


def _contents(messages: List[Dict[str, Any]]) -> Tuple[Optional[str], List[Any]]:
    from google.genai import types

    system: List[str] = []
    contents: List[Any] = []
    for m in messages:
        role = m.get("role")
        text = extract_text(m.get("content"))
        if role == "system":
            system.append(text)
            continue
        contents.append(types.Content(role="model" if role == "assistant" else "user", parts=[types.Part.from_text(text=text or " ")]))
    return ("\n\n".join(s for s in system if s) or None), contents


def _answer(resp: Any) -> Tuple[str, str, int]:
    """(answer text, thinking text, total tokens) — thought parts are kept out of the answer."""
    text, thought = [], []
    for cand in (getattr(resp, "candidates", None) or [])[:1]:
        for part in getattr(getattr(cand, "content", None), "parts", None) or []:
            t = getattr(part, "text", None)
            if not t:
                continue
            (thought if getattr(part, "thought", False) else text).append(t)
    meta = getattr(resp, "usage_metadata", None)
    tokens = int(getattr(meta, "total_token_count", 0) or 0) if meta is not None else 0
    return "".join(text), "".join(thought), tokens


def _call(route: ModelRoute, model: str, messages: List[Dict[str, Any]], json_mode: bool, effort: Optional[str]) -> Tuple[str, int]:
    from google.genai import types

    system, contents = _contents(messages)
    cfg: Dict[str, Any] = {"http_options": types.HttpOptions(timeout=int(route.timeout_ms))}
    if system:
        cfg["system_instruction"] = system
    if route.temperature is not None:
        cfg["temperature"] = route.temperature
    if route.max_tokens:
        cfg["max_output_tokens"] = int(route.max_tokens)
    tc = _thinking(model, effort)
    if tc is not None:
        cfg["thinking_config"] = tc
    if json_mode:
        cfg["response_mime_type"] = "application/json"
    resp = _client().models.generate_content(model=model, contents=contents, config=types.GenerateContentConfig(**cfg))
    text, _thought, tokens = _answer(resp)
    return text, tokens


def _attempt_model(route: ModelRoute, model: str, messages: List[Dict[str, Any]], json_mode: bool) -> Tuple[str, int]:
    effort = route.reasoning_effort
    attempts = max(1, int(settings.TOOL_MODEL_MAX_ATTEMPTS))
    attempt = 0
    while True:
        try:
            return _call(route, model, messages, json_mode, effort)
        except Exception as exc:
            if effort and _rejects_effort(exc):
                logger.info("%s rejected effort %s; retrying without it", model, effort)
                effort = None
                continue  # does not count as an attempt
            attempt += 1
            if attempt < attempts and _is_retryable(exc):
                delay = 2 ** attempt + random.uniform(0, 1)
                logger.info("%s on %s failed (%s); retry %d in %.1fs", route.role, model, type(exc).__name__, attempt, delay)
                time.sleep(delay)
                continue
            raise


def _metric(name: str, value: float = 1.0) -> None:
    try:
        from app import metrics  # type: ignore

        fn = getattr(metrics, "incr", None) or getattr(metrics, "record", None)
        if callable(fn):
            fn(name, value)
    except Exception:
        pass


def _order(route: ModelRoute) -> List[str]:
    first = route.model
    second = other_model(route.model, route.fallback_model) if route.fallback_model else None
    models = [first] + ([second] if second and second != first else [])
    if len(models) == 2 and speed.skipped(first):
        models.reverse()
    return models


def _run(route: ModelRoute, model: str, messages: List[Dict[str, Any]], json_mode: bool) -> Tuple[str, str, float, int]:
    t0 = time.monotonic()
    text, tokens = _attempt_model(route, model, messages, json_mode)
    return text, model, time.monotonic() - t0, tokens


def complete(role: str, messages: List[Dict[str, Any]], json_mode: bool = False) -> Tuple[str, str]:
    """Answer text and the model that produced it."""
    route = route_for(role)
    models = _order(route)
    errors: List[str] = []
    hedge = float(settings.TOOL_MODEL_HEDGE_SECONDS or 0)

    def ok(text: str, model: str, secs: float, tokens: int) -> Tuple[str, str]:
        speed.record(model, secs)
        _metric(f"llm.{role}.{model}.ok")
        _metric(f"llm.{role}.seconds", secs)
        _metric(f"llm.{role}.tokens", tokens)
        return text, model

    if hedge > 0 and len(models) == 2 and speed.expected(models[1]) < speed.expected(models[0]):
        first, second = models
        t0 = time.monotonic()
        futures = {_POOL.submit(_run, route, first, messages, json_mode): first}
        done, _ = concurrent.futures.wait(futures, timeout=hedge)
        if not done:
            futures[_POOL.submit(_run, route, second, messages, json_mode)] = second
        pending = set(futures)
        while pending:
            done, pending = concurrent.futures.wait(pending, return_when=concurrent.futures.FIRST_COMPLETED)
            for f in done:
                model = futures[f]
                try:
                    text, mdl, secs, tokens = f.result()
                except Exception as exc:
                    errors.append(f"{model}: {type(exc).__name__}: {exc}")
                    _metric(f"llm.{role}.{model}.error")
                    if _is_timeout(exc):
                        speed.strike(model, time.monotonic() - t0, "timed out")
                    continue
                if mdl == second:
                    speed.strike(first, time.monotonic() - t0, "lost the hedge")
                return ok(text, mdl, secs, tokens)
        raise LLMUnavailable(f"No model answered for '{role}': " + "; ".join(errors))

    for model in models:
        t0 = time.monotonic()
        try:
            text, mdl, secs, tokens = _run(route, model, messages, json_mode)
            return ok(text, mdl, secs, tokens)
        except Exception as exc:
            errors.append(f"{model}: {type(exc).__name__}: {exc}")
            _metric(f"llm.{role}.{model}.error")
            if _is_timeout(exc):
                speed.strike(model, time.monotonic() - t0, "timed out")
    raise LLMUnavailable(f"No model answered for '{role}': " + "; ".join(errors))


def complete_json(role: str, messages: List[Dict[str, Any]]) -> Tuple[Any, str]:
    text, model = complete(role, messages, json_mode=True)
    body = strip_fences(text)
    try:
        return json.loads(body), model
    except ValueError:
        start, end = body.find("{"), body.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(body[start:end + 1]), model
            except ValueError:
                pass
    raise ValueError(f"The model's answer for '{role}' is not valid JSON")
