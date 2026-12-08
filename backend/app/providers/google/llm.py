"""Chat completion and streaming on Gemini (Vertex AI).

Thinking, structured output, function calling and safety, returning
provider-neutral ``ChatResult`` / ``ChatChunk``. No retries besides two targeted
ones (schema fallback, malformed function call); callers own the retry policy.
All SDK errors go through ``errors.from_google_exception``.

Thinking: Gemini 2.5 takes ``thinking_budget``; Gemini 3.x/4 take
``thinking_level``. The two are never sent together; ``model_capabilities.yaml``
records the mode. ``max_tokens`` counts thinking tokens on Gemini, so when thinking
is on the budget's share is added to ``max_output_tokens``.
"""
from __future__ import annotations

import logging
from typing import Any, AsyncIterator, Dict, List, Optional

from app.config import map_model_name, settings
from app.providers.errors import InvalidRequest, SafetyBlocked, from_google_exception
from app.providers.google import messages as conv
from app.providers.google import models_catalog
from app.providers.ports import ChatChunk, ChatResult

logger = logging.getLogger(__name__)

# Default thinking budgets per reasoning effort (Gemini 2.5 budget mode).
DEFAULT_BUDGETS = {"none": 0, "low": 1024, "medium": 8192, "high": 24576}
# Extra output allowance per thinking level (level mode) so the answer keeps its budget.
LEVEL_ALLOWANCE = {"minimal": 0, "low": 1024, "medium": 8192, "high": 24576, "xhigh": 32768}


def resolve_model(name: Optional[str]) -> str:
    """``MODEL_ALIASES`` -> ``map_model_name`` legacy aliases -> the name as given."""
    if not name:
        name = settings.DEFAULT_AGENT_MODEL
    aliases = settings.MODEL_ALIASES or {}
    resolved = aliases.get(name, name)
    resolved = map_model_name(resolved)
    return resolved if isinstance(resolved, str) else str(resolved)


def _budget_for(model: str, effort: str) -> int:
    budgets = dict(DEFAULT_BUDGETS)
    budgets.update({k: int(v) for k, v in (settings.THINKING_BUDGETS or {}).items() if str(v).lstrip("-").isdigit()})
    budget = budgets.get(effort, budgets["medium"])
    return max(budget, models_catalog.min_thinking_budget(model))


def thinking_config(model: str, effort: Optional[str], want_thinking: bool) -> tuple[Optional[Any], int]:
    """(ThinkingConfig | None, extra output tokens to add for thinking)."""
    from google.genai import types

    mode = models_catalog.thinking_mode(model)
    if mode == "none":
        return None, 0
    if effort in (None, "", "omit") and not want_thinking:
        return None, 0
    if mode == "budget":
        if effort in (None, "", "omit"):
            return types.ThinkingConfig(include_thoughts=True), 0
        budget = _budget_for(model, effort)
        return types.ThinkingConfig(thinking_budget=budget, include_thoughts=bool(want_thinking and budget)), budget
    level = models_catalog.level_for_effort(model, effort) if effort not in (None, "", "omit") else None
    if level is None:
        return types.ThinkingConfig(include_thoughts=bool(want_thinking)), 0
    return (
        types.ThinkingConfig(thinking_level=level.upper(), include_thoughts=bool(want_thinking)),
        LEVEL_ALLOWANCE.get(level, 0),
    )


def _safety_settings(guardrails: Any) -> Optional[List[Any]]:
    try:
        from app.providers.google import safety

        return safety.settings_for(guardrails)
    except Exception as exc:  # safety module unavailable or bad guardrail config
        logger.debug("safety settings skipped: %s", exc)
        return None


def build_config(req: Dict[str, Any], model: str, system: Optional[str]) -> Any:
    from google.genai import types

    cfg: Dict[str, Any] = {}
    if system:
        cfg["system_instruction"] = system
    for src, dst in (("temperature", "temperature"), ("top_p", "top_p"), ("random_seed", "seed")):
        if req.get(src) is not None:
            cfg[dst] = req[src]
    stop = req.get("stop")
    if stop:
        cfg["stop_sequences"] = [stop] if isinstance(stop, str) else list(stop)
    cfg.update(conv.response_format_to_config(req.get("response_format")))
    tools = list(conv.tools_to_gemini(req.get("tools")))
    tools.extend(req.get("extra_tools") or [])  # built-ins prepared by agent_runtime
    if tools:
        cfg["tools"] = tools
        tc = conv.tool_choice_to_config(req.get("tool_choice"))
        if tc is not None:
            cfg["tool_config"] = tc
        cfg["automatic_function_calling"] = types.AutomaticFunctionCallingConfig(disable=True)
    settings_list = _safety_settings(req.get("guardrails"))
    if settings_list:
        cfg["safety_settings"] = settings_list
    tcfg, extra = thinking_config(model, req.get("reasoning_effort"), bool(req.get("want_thinking")))
    if tcfg is not None:
        cfg["thinking_config"] = tcfg
    if req.get("max_tokens"):
        cfg["max_output_tokens"] = int(req["max_tokens"]) + int(extra)
    timeout_ms = int(req.get("timeout_ms") or settings.LLM_DEFAULT_TIMEOUT_MS)
    cfg["http_options"] = types.HttpOptions(timeout=timeout_ms)
    if req.get("response_modalities"):
        cfg["response_modalities"] = req["response_modalities"]
    return types.GenerateContentConfig(**cfg)


def _is_schema_error(err: Exception) -> bool:
    text = str(getattr(err, "message", err)).lower()
    return "schema" in text and ("invalid" in text or "unsupported" in text or "not supported" in text)


def _drop_schema(cfg: Any) -> Any:
    return cfg.model_copy(update={"response_schema": None, "response_json_schema": None, "response_mime_type": "application/json"})


def _safety_error(reason: str) -> SafetyBlocked:
    return SafetyBlocked(message=f"The model declined to answer (safety: {reason}).", details={"reason": reason})


async def complete(ctx: Any, req: Dict[str, Any]) -> ChatResult:
    from app.providers.google import clients

    model = resolve_model(req.get("model"))
    system, contents = conv.to_gemini(req.get("messages") or [])
    if not contents:
        raise InvalidRequest(message="The request has no user or assistant messages.")
    cfg = build_config(req, model, system)
    client = clients.genai(ctx)
    retried_schema = retried_call = False
    while True:
        try:
            resp = await client.aio.models.generate_content(model=model, contents=contents, config=cfg)
        except Exception as exc:
            err = from_google_exception(exc)
            if not retried_schema and err.status == 400 and _is_schema_error(err) and (cfg.response_schema or cfg.response_json_schema):
                retried_schema = True
                cfg = _drop_schema(cfg)
                continue
            raise err from exc
        result = conv.from_gemini(resp, model, want_thinking=bool(req.get("want_thinking")))
        if result.finish_reason == "malformed_function_call" and not retried_call:
            retried_call = True
            cfg = cfg.model_copy(update={"temperature": 0})
            continue
        if result.finish_reason == "malformed_function_call":
            result = _with_finish(result, "error")
        if result.finish_reason == "error":
            reason = conv.safety_reason(resp)
            if reason and not (result.content or result.tool_calls):
                raise _safety_error(reason)
        return result


def _with_finish(result: ChatResult, finish: str) -> ChatResult:
    from dataclasses import replace

    return replace(result, finish_reason=finish)


async def stream(ctx: Any, req: Dict[str, Any]) -> AsyncIterator[ChatChunk]:
    from app.providers.google import clients

    model = resolve_model(req.get("model"))
    system, contents = conv.to_gemini(req.get("messages") or [])
    if not contents:
        raise InvalidRequest(message="The request has no user or assistant messages.")
    cfg = build_config(req, model, system)
    client = clients.genai(ctx)
    try:
        iterator = await client.aio.models.generate_content_stream(model=model, contents=contents, config=cfg)
    except Exception as exc:
        err = from_google_exception(exc)
        if err.status == 400 and _is_schema_error(err) and (cfg.response_schema or cfg.response_json_schema):
            cfg = _drop_schema(cfg)
            try:
                iterator = await client.aio.models.generate_content_stream(model=model, contents=contents, config=cfg)
            except Exception as exc2:
                raise from_google_exception(exc2) from exc2
        else:
            raise err from exc
    calls = 0
    last_usage = None
    finished = False
    try:
        async for raw in iterator:
            chunk = conv.chunk_from_gemini(raw, call_index_start=calls)
            calls += len(chunk.tool_call_deltas)
            meta = getattr(raw, "usage_metadata", None)
            if meta is not None:
                last_usage = conv.usage_from(meta)
            if chunk.finish_reason == "error" and not (chunk.content_delta or chunk.tool_call_deltas):
                reason = conv.safety_reason(raw)
                if reason:
                    raise _safety_error(reason)
            if chunk.finish_reason:
                finished = True
                if chunk.finish_reason == "malformed_function_call":
                    chunk = ChatChunk(finish_reason="error", usage=chunk.usage or last_usage)
                elif chunk.usage is None and last_usage is not None:
                    chunk = ChatChunk(
                        content_delta=chunk.content_delta,
                        thinking_delta=chunk.thinking_delta,
                        tool_call_deltas=chunk.tool_call_deltas,
                        finish_reason=chunk.finish_reason,
                        usage=last_usage,
                    )
            if chunk.content_delta or chunk.thinking_delta or chunk.tool_call_deltas or chunk.finish_reason:
                yield chunk
    except SafetyBlocked:
        raise
    except Exception as exc:
        raise from_google_exception(exc) from exc
    if not finished:
        yield ChatChunk(finish_reason="tool_calls" if calls else "stop", usage=last_usage)
