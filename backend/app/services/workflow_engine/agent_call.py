"""Call an agent from a workflow step so that one slow model cannot fail a run.

Its own time limit, rate-limit and transient retries, and a hedge: after
``AGENT_HEDGE_SECONDS`` the agent's own definition is also run on a fallback model,
and the first success wins. Agents whose tools only the agent runtime can execute
(document library, connectors, web search, code interpreter) or that hand off are
not portable to a plain model call, so they are retried on their own model.

Rate-limit and transient detection use ``providers.errors``. The calls are blocking
SDK calls run in threads, so the event loop never waits on a model.
"""
from __future__ import annotations

import asyncio
import logging
import random
import threading
import time
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

RATE_LIMIT_ATTEMPTS = 5
RATE_LIMIT_BASE = 2.0
_PROFILE_TTL = 60.0
_SAMPLING = ("temperature", "top_p", "max_tokens", "random_seed", "frequency_penalty", "presence_penalty", "stop",
             "response_format", "tool_choice")

_profiles: Dict[str, tuple] = {}
_lock = threading.Lock()


def _is_rate_limit(exc: BaseException) -> bool:
    from app.providers.errors import is_rate_limit

    text = str(exc).lower()
    return is_rate_limit(exc) or "rate limit" in text or "too many requests" in text or " 429" in f" {text}"


def _is_transient(exc: BaseException) -> bool:
    from app.providers.errors import is_transient
    from app.services.workflow_engine import failures

    return is_transient(exc) or failures.is_transient(str(exc), "agent")


def _with_rate_limit_backoff(call: Callable[[], Any]) -> Any:
    for attempt in range(RATE_LIMIT_ATTEMPTS):
        try:
            return call()
        except Exception as exc:  # noqa: BLE001
            if not _is_rate_limit(exc) or attempt == RATE_LIMIT_ATTEMPTS - 1:
                raise
            delay = RATE_LIMIT_BASE * (2 ** attempt) + random.uniform(0, 1)
            logger.info("Rate limited; retrying in %.1fs (attempt %d)", delay, attempt + 1)
            time.sleep(delay)
    return None  # pragma: no cover


def fallback_model(model: Optional[str]) -> Optional[str]:
    from app.config import settings

    fb = (settings.AGENT_FALLBACK_MODEL or "").strip()
    if not fb or fb.lower() in ("none", "off"):
        return None
    if fb == model:
        small = (settings.AGENT_MODEL_SMALL or "").strip()
        return small if small and small != model else None
    return fb


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        try:
            return value.model_dump()
        except TypeError:
            pass
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _fetch_profile(agent_id: str, client: Any = None) -> Dict[str, Any]:
    if client is None:
        from app.dependencies import get_ai_client

        client = get_ai_client()
    agent = _plain(client.agents.get(agent_id))
    tools = [_plain(t) for t in (agent.get("tools") or [])]
    portable = all((t.get("type") or "function") == "function" for t in tools) and not agent.get("handoffs")
    return {"model": agent.get("model"), "instructions": agent.get("instructions") or "", "tools": tools,
            "guardrails": agent.get("guardrails") or [], "completion_args": agent.get("completion_args") or {},
            "portable": portable}


def profile(agent_id: str, client: Any = None) -> Optional[Dict[str, Any]]:
    now = time.time()
    with _lock:
        hit = _profiles.get(agent_id)
        if hit and now - hit[0] < _PROFILE_TTL:
            return hit[1]
    try:
        prof = _fetch_profile(agent_id, client)
    except Exception as exc:  # noqa: BLE001
        logger.debug("profile for %s unavailable: %s", agent_id, exc)
        return None
    with _lock:
        _profiles[agent_id] = (now, prof)
    return prof


def forget(agent_id: str) -> None:
    with _lock:
        _profiles.pop(agent_id, None)


def fallback_kwargs(prof: Dict[str, Any], model: str, messages: List[Dict[str, Any]], timeout_ms: int) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {"model": model, "timeout_ms": timeout_ms}
    system = [{"role": "system", "content": prof["instructions"]}] if prof.get("instructions") else []
    kwargs["messages"] = system + list(messages)
    if prof.get("tools"):
        kwargs["tools"] = prof["tools"]
    if prof.get("guardrails"):
        try:
            from app.services.agent_service import build_guardrails

            kwargs["guardrails"] = build_guardrails(prof["guardrails"])
        except Exception:  # noqa: BLE001 - guardrails are applied by the runtime when present
            kwargs["guardrails"] = prof["guardrails"]
    for key in _SAMPLING:
        value = (prof.get("completion_args") or {}).get(key)
        if value is not None:
            kwargs[key] = value
    return kwargs


async def _quiet(task: "asyncio.Future") -> None:
    try:
        await task
    except BaseException:  # noqa: BLE001 - the answer is no longer needed
        pass


async def complete(client: Any, agent_id: str, messages: List[Dict[str, Any]], step_id: str,
                   extra: Optional[Dict[str, Any]] = None, trace: Optional[Dict[str, Any]] = None) -> Any:
    from app.config import settings
    from app.core import model_speed

    extra = dict(extra or {})
    extra.pop("agent_id", None)
    timeout_ms = max(20, int(settings.AGENT_CALL_TIMEOUT_SECONDS or 180)) * 1000
    hedge = float(settings.AGENT_HEDGE_SECONDS or 40)

    def own_sync() -> Any:
        return _with_rate_limit_backoff(lambda: client.agents.complete(agent_id, messages, timeout_ms=timeout_ms, **extra))

    prof = None
    fb: Optional[str] = None
    if fallback_model("") is not None:
        prof = await asyncio.to_thread(profile, agent_id, client)
        if prof and prof.get("portable") and not extra.get("conversation_id"):
            fb = fallback_model(prof.get("model"))
    own_model = (prof or {}).get("model")

    def fb_sync() -> Any:
        kwargs = fallback_kwargs(prof or {}, fb or "", messages, timeout_ms)
        return _with_rate_limit_backoff(lambda: client.chat.complete(**kwargs))

    def used_fallback(why: str) -> None:
        logger.warning("Step %s: agent %s answered by the fallback model %s (%s)", step_id, agent_id, fb, why)
        if trace is not None:
            trace.update({"model": fb, "fallback": True, "why": why})

    async def timed(fn: Callable[[], Any], model: Optional[str]) -> Any:
        started = time.monotonic()
        result = await asyncio.to_thread(fn)
        model_speed.record(model, time.monotonic() - started)
        return result

    # the breaker has the agent's model skipped: fallback first, own model as the backup
    if fb and model_speed.skipped(own_model):
        try:
            result = await timed(fb_sync, fb)
            used_fallback(f"{own_model} is skipped as slow")
            return result
        except Exception as exc:  # noqa: BLE001
            if not _is_transient(exc):
                raise
            return await timed(own_sync, own_model)

    started = time.monotonic()
    own_task = asyncio.ensure_future(timed(own_sync, own_model))
    done, _ = await asyncio.wait({own_task}, timeout=hedge)
    if own_task in done:
        try:
            return own_task.result()
        except Exception as exc:  # noqa: BLE001
            if not _is_transient(exc):
                raise
            model_speed.strike(own_model, time.monotonic() - started, f"step {step_id}: {exc}")
            if fb:
                result = await timed(fb_sync, fb)
                used_fallback(f"{own_model} failed: {exc}")
                return result
            return await timed(own_sync, own_model)

    if not fb:
        try:
            return await own_task
        except Exception as exc:  # noqa: BLE001
            if not _is_transient(exc):
                raise
            return await timed(own_sync, own_model)

    fb_task = asyncio.ensure_future(timed(fb_sync, fb))
    pending = {own_task, fb_task}
    errors: Dict[str, BaseException] = {}
    while pending:
        done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            which = "own" if task is own_task else "fallback"
            try:
                result = task.result()
            except Exception as exc:  # noqa: BLE001
                if not _is_transient(exc):
                    for p in pending:
                        asyncio.ensure_future(_quiet(p))
                    raise
                errors[which] = exc
                continue
            for p in pending:
                asyncio.ensure_future(_quiet(p))
            if which == "fallback":
                model_speed.strike(own_model, time.monotonic() - started,
                                   f"no answer in {int(hedge)}s; the fallback answered first", decisive=True)
                used_fallback(f"{own_model} gave no answer within {int(hedge)}s")
            return result
    raise errors.get("own") or errors.get("fallback") or RuntimeError("The agent did not answer")
