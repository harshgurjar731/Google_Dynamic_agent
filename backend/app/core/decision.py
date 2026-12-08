"""The single mechanism every orchestration layer uses to ask the model one focused
question and get back a JSON object, and ``DecisionLayer``, the base of every decision
layer.

- The Google Gen AI SDK is synchronous: every call runs in ``asyncio.to_thread``,
  otherwise a long planning call freezes the whole API server.
- A fair FIFO gate per credential fingerprint (``runtime.key_gate``) so one workspace
  cannot starve another; rate-limit backoff sleeps *outside* the gate, with jitter so
  facet layers started together do not retry in lockstep.
- When Gemini rejects the thinking setting ("thinking_budget … is not supported",
  "Thinking is not supported for this model") the call is retried once without
  ``reasoning_effort``.
- Hedging: a slow primary is raced against a faster fallback after
  ``DECISION_HEDGE_SECONDS``; the breaker in ``model_speed`` skips a primary that keeps
  losing. A decision failure is never fatal: the layer's ``fallback`` writes a default.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn
from app.core import stages

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_MS = 120000
LONG_TIMEOUT_MS = 240000
_REASK = "Your previous reply could not be read. Reply with exactly one JSON object, as specified, and nothing else."


class DecisionTimeout(Exception):
    def __init__(self, phase: str, timeout_ms: int):
        self.phase = phase
        super().__init__(f"The '{phase}' step timed out after {int(timeout_ms / 1000)}s. The request may be too "
                         f"broad — try narrowing it.")


class DecisionRateLimited(Exception):
    def __init__(self, phase: str, attempts: int):
        self.phase = phase
        super().__init__(f"The '{phase}' step was rate limited after {attempts} attempts.")


def _settings():
    from app.config import settings

    return settings


def _concurrency_gate() -> asyncio.Semaphore:
    from app.core import runtime

    return runtime.key_gate("decision", int(getattr(_settings(), "DECISION_CONCURRENCY", 6) or 6))


def _rate_limit_retry_after(exc: BaseException) -> Optional[float]:
    status = getattr(exc, "status_code", None) or getattr(exc, "raw_status_code", None) or getattr(exc, "status", None)
    text = str(exc).lower()
    is_429 = status == 429 or "status 429" in text or "rate limit" in text
    if not is_429:
        try:
            from app.providers.errors import is_rate_limit

            is_429 = bool(is_rate_limit(exc))
        except Exception:  # noqa: BLE001
            is_429 = False
    if not is_429:
        return None
    headers = getattr(exc, "headers", None) or getattr(getattr(exc, "response", None), "headers", None) or {}
    for key in ("retry-after", "Retry-After", "x-ratelimit-reset"):
        try:
            value = headers.get(key) if hasattr(headers, "get") else None
        except Exception:  # noqa: BLE001
            value = None
        if value is not None:
            try:
                return max(0.0, float(value))
            except (TypeError, ValueError):
                continue
    return 0.0


def parse_json(raw: Any, fallback: Any = None) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    text = str(raw or "").strip()
    if not text:
        return fallback
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        pass
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        try:
            return json.loads(text[start:end + 1])
        except (TypeError, ValueError):
            pass
    return fallback


# --------------------------------------------------------------------------- model capability
_capability_cache: Dict[str, Any] = {"mtime": None, "index": {}}


def reasoning_capable(model: Optional[str]) -> Optional[bool]:
    if not model:
        return None
    try:
        from app.app_settings import catalog

        path = catalog._path()
        mtime = os.path.getmtime(path) if os.path.exists(path) else None
        if mtime != _capability_cache["mtime"]:
            _capability_cache["index"] = catalog.index()
            _capability_cache["mtime"] = mtime
        card = _capability_cache["index"].get(model)
    except Exception:  # noqa: BLE001
        return None
    if not card:
        return None
    caps = card.get("capabilities") or {}
    return bool(caps["reasoning"]) if "reasoning" in caps else None


def _orchestrator_effort(model: str, tier: Optional[str]) -> Optional[str]:
    effort = (getattr(_settings(), "ORCHESTRATOR_REASONING_EFFORT", "") or "").strip().lower()
    if tier == "fast" or effort in ("", "none", "omit"):
        return None
    if reasoning_capable(model) is False:
        return None
    return effort


def _orchestrator_fallback(model: str) -> Optional[str]:
    from app import llm_routes

    fb = (getattr(_settings(), "ORCHESTRATOR_FALLBACK_MODEL", "") or "").strip()
    if not fb or fb.lower() in ("none", "off"):
        return None
    other = llm_routes.other_model(model, fb)
    return other if other and other != model else None


def rejects_effort(exc: BaseException) -> bool:
    text = str(exc).lower()
    if "thinking_budget" in text and "not supported" in text:
        return True
    if "thinking is not supported" in text:
        return True
    return ("reasoning_effort" in text or "thinking" in text) and any(
        s in text for s in ("not supported", "not enabled", "invalid", "unsupported"))


def _is_timeout(exc: BaseException) -> bool:
    text = str(exc).lower()
    return isinstance(exc, (asyncio.TimeoutError, TimeoutError)) or "timed out" in text or "timeout" in text


async def _complete(client: Any, model: str, messages: List[Dict[str, Any]], effort: Optional[str],
                    temperature: Optional[float], timeout_ms: int, fallback: Optional[str]) -> Any:
    from app.core import model_speed

    def call(m: str) -> Any:
        kwargs: Dict[str, Any] = {"model": m, "messages": messages, "response_format": {"type": "json_object"},
                                  "timeout_ms": timeout_ms}
        if effort:
            kwargs["reasoning_effort"] = effort
        elif temperature is not None:
            kwargs["temperature"] = temperature
        started = time.monotonic()
        try:
            result = client.chat.complete(**kwargs)
        except Exception as exc:  # noqa: BLE001
            if "reasoning_effort" in kwargs and rejects_effort(exc):
                kwargs.pop("reasoning_effort", None)
                if temperature is not None:
                    kwargs["temperature"] = temperature
                result = client.chat.complete(**kwargs)
            else:
                raise
        model_speed.record(m, time.monotonic() - started)
        return result

    async def run(m: str) -> Any:
        return await asyncio.to_thread(call, m)

    if fallback and model_speed.skipped(model):
        try:
            return await run(fallback)
        except Exception as exc:  # noqa: BLE001
            if _rate_limit_retry_after(exc) is not None:
                raise
            return await run(model)

    started = time.monotonic()
    primary = asyncio.ensure_future(run(model))
    hedge = float(getattr(_settings(), "DECISION_HEDGE_SECONDS", 45) or 0)
    wait_for = None
    if fallback and hedge > 0 and model_speed.expected(fallback) < model_speed.expected(model):
        wait_for = hedge
    done, _ = await asyncio.wait({primary}, timeout=wait_for)
    if primary in done:
        try:
            return primary.result()
        except Exception as exc:  # noqa: BLE001
            if _rate_limit_retry_after(exc) is not None or not fallback:
                raise
            model_speed.strike(model, time.monotonic() - started, str(exc)[:200])
            return await run(fallback)

    secondary = asyncio.ensure_future(run(fallback))
    pending = {primary, secondary}
    errors: Dict[str, BaseException] = {}
    while pending:
        done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            which = "primary" if task is primary else "fallback"
            try:
                result = task.result()
            except Exception as exc:  # noqa: BLE001
                errors[which] = exc
                continue
            for p in pending:
                p.add_done_callback(lambda t: t.cancelled() or t.exception())
            if which == "fallback":
                model_speed.strike(model, time.monotonic() - started,
                                   f"no answer in {int(hedge)}s; the fallback answered first", decisive=True)
            return result
    raise errors.get("primary") or errors.get("fallback") or RuntimeError("No model answered")


async def decide(client: Any, model: Any = None, system: str = "", user: str = "", phase: str = "decision",
                 timeout_ms: int = DEFAULT_TIMEOUT_MS, temperature: Optional[float] = 0.1,
                 tier: Optional[str] = None) -> str:
    """Ask one question; returns the answer text."""
    from app import llm_routes

    settings = _settings()
    route = model if hasattr(model, "model") and hasattr(model, "role") else None
    if route is not None:
        chosen = route.model
        effort = route.reasoning_effort if tier != "fast" else None
        timeout_ms = max(int(timeout_ms or 0), int(route.timeout_ms or 0))
        if route.temperature is not None:
            temperature = route.temperature
        fallback = llm_routes.other_model(chosen, route.fallback_model) if route.fallback_model else None
    else:
        chosen = model or getattr(settings, "ORCHESTRATOR_MODEL", None)
        if not chosen:
            raise ValueError("No model is configured for decisions (ORCHESTRATOR_MODEL).")
        effort = _orchestrator_effort(chosen, tier)
        fallback = _orchestrator_fallback(chosen)
    if fallback == chosen:
        fallback = None

    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    attempts = max(1, int(getattr(settings, "DECISION_MAX_RETRIES", 4) or 4))
    base = float(getattr(settings, "DECISION_RETRY_BASE_SECONDS", 2.0) or 2.0)
    for attempt in range(attempts):
        try:
            async with _concurrency_gate():
                result = await _complete(client, chosen, messages, effort, temperature, timeout_ms, fallback)
            return llm_routes.extract_text(result.choices[0].message.content)
        except Exception as exc:  # noqa: BLE001
            if _is_timeout(exc):
                raise DecisionTimeout(phase, timeout_ms) from exc
            retry_after = _rate_limit_retry_after(exc)
            if retry_after is None:
                raise
            if attempt == attempts - 1:
                raise DecisionRateLimited(phase, attempts) from exc
            delay = (retry_after or base * (2 ** attempt)) + random.uniform(0, base / 2)
            logger.info("'%s' rate limited; retrying in %.1fs (attempt %d/%d)", phase, delay, attempt + 1, attempts)
            await asyncio.sleep(delay)  # outside the gate
    raise DecisionRateLimited(phase, attempts)  # pragma: no cover


# --------------------------------------------------------------------------- layers
class DecisionLayer(Layer):
    name = "decision"
    phase = "decision"
    timeout_ms = DEFAULT_TIMEOUT_MS
    temperature: Optional[float] = 0.1
    status_message: Optional[str] = None
    route: Optional[str] = None
    tier: str = "deep"  # deep | fast
    process_view: Optional[str] = None
    guidance_view: Optional[str] = None
    industry_view: Optional[str] = None
    uses_prerequisites = False
    max_repairs = 2
    rewindable = False

    # ---- hooks
    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        raise NotImplementedError

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        raise NotImplementedError

    def fallback(self, ctx: PipelineContext) -> None:
        return None

    def postconditions(self, ctx: PipelineContext) -> List[str]:
        return []

    def model_for(self, ctx: PipelineContext) -> Any:
        if self.route:
            from app import llm_routes

            return llm_routes.route_for(self.route)
        return getattr(_settings(), "ORCHESTRATOR_MODEL", None)

    # ---- context blocks
    def _focus(self, ctx: PipelineContext) -> Optional[str]:
        return None

    def process_block(self, ctx: PipelineContext) -> str:
        if not self.process_view:
            return ""
        try:
            from app.process import pipeline as process_pipeline

            return process_pipeline.block(ctx, self.process_view, self._focus(ctx)) or ""
        except Exception as exc:  # noqa: BLE001
            logger.debug("process block for %s skipped: %s", self.name, exc)
            return ""

    def guidance_block(self, ctx: PipelineContext) -> str:
        view = self.guidance_view or self.process_view
        if not view:
            return ""
        try:
            from app.knowledge import pipeline as knowledge_pipeline

            return knowledge_pipeline.block(ctx, view, self._focus(ctx)) or ""
        except Exception as exc:  # noqa: BLE001
            logger.debug("guidance block for %s skipped: %s", self.name, exc)
            return ""

    def industry_block(self, ctx: PipelineContext) -> str:
        view = self.industry_view or self.process_view
        if not view:
            return ""
        try:
            from app.knowledge import industry_pipeline

            return industry_pipeline.block(ctx, view, self._focus(ctx)) or ""
        except Exception as exc:  # noqa: BLE001
            logger.debug("industry block for %s skipped: %s", self.name, exc)
            return ""

    def prerequisites_block(self, ctx: PipelineContext) -> str:
        if not self.uses_prerequisites:
            return ""
        try:
            from app.build_prereqs import guidance

            text = guidance.block(ctx)
            return f"\n\n{text}" if text else ""
        except Exception as exc:  # noqa: BLE001
            logger.debug("prerequisites block for %s skipped: %s", self.name, exc)
            return ""

    def _record_refs(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        for mod in ("app.process.pipeline", "app.knowledge.pipeline", "app.knowledge.industry_pipeline"):
            try:
                import importlib

                importlib.import_module(mod).record_refs(ctx, self.name, data)
            except Exception as exc:  # noqa: BLE001
                logger.debug("%s.record_refs skipped for %s: %s", mod, self.name, exc)

    # ---- asking
    async def _ask(self, ctx: PipelineContext, system: str, user: str) -> Any:
        raw = await decide(ctx.client, self.model_for(ctx), system, user, phase=self.phase,
                           timeout_ms=self.timeout_ms, temperature=self.temperature, tier=self.tier)
        data = parse_json(raw)
        if not isinstance(data, dict):
            raw = await decide(ctx.client, self.model_for(ctx), system, f"{user}\n\n{_REASK}", phase=self.phase,
                               timeout_ms=self.timeout_ms, temperature=self.temperature, tier=self.tier)
            data = parse_json(raw)
        return data

    def _overrides_postconditions(self) -> bool:
        return type(self).postconditions is not DecisionLayer.postconditions

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        if self.status_message:
            ctx.emit("status", {"message": self.status_message})
        try:
            system, user = self.build_prompt(ctx)
            user = (user + self.process_block(ctx) + self.guidance_block(ctx) + self.industry_block(ctx)
                    + self.prerequisites_block(ctx))
            repairs = stages.repair_issues_for(ctx, self.name)
            if repairs:
                user += "\n\n" + stages.repair_block(repairs)
            label = "Fix what the checks found" if repairs else "Decide"
            async with stages.sublayer(ctx, self.name, "decide", label=label) as row:
                data = await self._ask(ctx, system, user)
                if not isinstance(data, dict):
                    raise ValueError("The model did not return a JSON object.")
                self.apply(ctx, data)
                row.summary = (data.get("reasoning") or "")[:300] or None
            if self._overrides_postconditions():
                problems = self.postconditions(ctx) or []
                for attempt in range(1, self.max_repairs + 1):
                    sub_id = "check" if attempt == 1 else f"check_{attempt}"
                    async with stages.sublayer(ctx, self.name, sub_id, label="Check the answer") as row:
                        if not problems:
                            row.summary = "No problems found."
                            break
                        previous = json.dumps(data, ensure_ascii=False, default=str)[:12000]
                        repair_user = (f"{user}\n\n## YOUR PREVIOUS ANSWER\n{previous}\n\n"
                                       + stages.repair_block(problems))
                        fixed = await self._ask(ctx, system, repair_user)
                        if isinstance(fixed, dict):
                            data = fixed
                            self.apply(ctx, data)
                        problems = self.postconditions(ctx) or []
                        row.summary = f"{len(problems)} problem(s) remain." if problems else "Fixed."
                if problems:
                    ctx.metadata.setdefault("unresolved_postconditions", {})[self.name] = problems
            self._record_refs(ctx, data)
            reasoning = data.get("reasoning") if isinstance(data, dict) else None
            if reasoning:
                ctx.set_layer_summary(self.name, str(reasoning)[:500])
        except DecisionTimeout as exc:
            logger.warning("%s: %s", self.name, exc)
            ctx.set_layer_summary(self.name, "Timed out — a default was used instead.")
            self.fallback(ctx)
        except DecisionRateLimited as exc:
            logger.warning("%s: %s", self.name, exc)
            ctx.set_layer_summary(self.name, "Rate limited by the model API — a default was used instead.")
            self.fallback(ctx)
        except Exception as exc:  # noqa: BLE001 - never fatal
            logger.warning("%s could not be decided: %s", self.name, exc)
            ctx.set_layer_summary(self.name, "Could not be decided — a default was used instead.")
            self.fallback(ctx)
        return await next(ctx)


class AgentDecisionLayer(DecisionLayer):
    """Skipped when an agent is already fixed (``agent_id``) or this is a follow-up."""

    def should_run(self, ctx: PipelineContext) -> bool:
        return self.enabled and not ctx.agent_id and not ctx.conversation_id
