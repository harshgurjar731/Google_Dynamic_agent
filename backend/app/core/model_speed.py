"""How fast each model actually answers, per process, so a slow model cannot stall a build.

Drives the hedging (``core.decision``, ``workflow_engine.agent_call``), a circuit
breaker that skips slow models, and a short responsiveness probe run before an
agent is created on a model. Nothing is persisted: a restart starts from the priors.

Measured: a plan took 140 minutes waiting on a large model at 140–190 s per decision
against 6–16 s on a medium one; a drafting agent on a large model took 148 s to
write 77 characters. A "repeat this sentence" probe did not tell models apart,
hence the structured reply task below.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from typing import Any, Dict, Iterable, Optional, Tuple

logger = logging.getLogger(__name__)

STRIKES = 2
OPEN_SECONDS = 900
MAX_OPEN_SECONDS = 14400
PROBE_SECONDS = 12.0
PROBE_TTL = 900

_PROBE_SYSTEM = (
    "You are a step in an automated workflow. From the record you are given, write the customer a reply of exactly "
    "three sentences: greet them by name, state the outcome and the amount, and say what happens next. Use only the "
    'values in the record. Return JSON: {"reply": "..."}.'
)
_PROBE_USER = json.dumps({"customer_name": "Alex Morgan", "order_id": "ORD-1042", "outcome": "refund",
                          "amount_gbp": 18.5, "refund_days": 5, "reason": "item arrived damaged"})

_lock = threading.Lock()
_stats: Dict[str, Dict[str, Any]] = {}
_probes: Dict[str, Tuple[float, Optional[bool]]] = {}


def _entry(model: str) -> Dict[str, Any]:
    return _stats.setdefault(model, {"ewma": None, "strikes": 0, "opens": 0, "open_until": 0.0})


def record(model: Optional[str], seconds: float) -> None:
    if not model:
        return
    with _lock:
        e = _entry(model)
        e["ewma"] = seconds if e["ewma"] is None else 0.6 * e["ewma"] + 0.4 * seconds
        e["strikes"] = 0
        if e["open_until"] <= time.time():
            e["opens"] = 0  # a late answer from a skipped model is not a recovery


def strike(model: Optional[str], seconds: float, why: str, decisive: bool = False) -> None:
    if not model:
        return
    with _lock:
        e = _entry(model)
        blended = seconds if e["ewma"] is None else 0.6 * e["ewma"] + 0.4 * seconds
        e["ewma"] = max(e["ewma"] or 0.0, blended)
        e["strikes"] += 1
        if decisive or e["strikes"] >= STRIKES:
            duration = min(MAX_OPEN_SECONDS, OPEN_SECONDS * (2 ** e["opens"]))
            e["open_until"] = time.time() + duration
            e["opens"] += 1
            e["strikes"] = 0
            logger.warning("Model %s is answering slowly (%s) — using the fallback model for the next %d min",
                           model, why, int(duration // 60))


def skipped(model: Optional[str]) -> bool:
    if not model:
        return False
    with _lock:
        e = _stats.get(model)
        return bool(e and e["open_until"] > time.time())


def expected(model: Optional[str]) -> float:
    with _lock:
        e = _stats.get(model or "")
        if e and e["ewma"] is not None:
            return float(e["ewma"])
    return 90.0 if "large" in (model or "").lower() else 12.0


def snapshot() -> Dict[str, Dict[str, Any]]:
    now = time.time()
    with _lock:
        return {m: {"seconds": round(e["ewma"], 2) if e["ewma"] is not None else None,
                    "skipped_for": max(0, int(e["open_until"] - now))} for m, e in _stats.items()}


def reset() -> None:
    with _lock:
        _stats.clear()
        _probes.clear()


def _probe_sync(client: Any, model: str) -> Optional[bool]:
    from app.providers.errors import is_rate_limit, is_transient

    started = time.monotonic()
    try:
        client.chat.complete(model=model, messages=[{"role": "system", "content": _PROBE_SYSTEM},
                                                    {"role": "user", "content": _PROBE_USER}],
                             response_format={"type": "json_object"}, timeout_ms=int(PROBE_SECONDS * 1000))
    except Exception as exc:  # noqa: BLE001
        if is_transient(exc) and not is_rate_limit(exc):
            return False
        logger.info("Responsiveness probe for %s could not be judged: %s", model, exc)
        return None
    took = time.monotonic() - started
    record(model, took)
    return took <= PROBE_SECONDS


async def responsive(client: Any, model: str) -> Optional[bool]:
    if skipped(model):
        return False
    with _lock:
        cached = _probes.get(model)
    if cached and time.time() - cached[0] < PROBE_TTL:
        return cached[1]
    result = await asyncio.to_thread(_probe_sync, client, model)
    with _lock:
        _probes[model] = (time.time(), result)
    if result is False:
        strike(model, PROBE_SECONDS, "a three-sentence test reply took more than 12s", decisive=True)
    return result


async def responsive_model(client: Any, model: str, candidates: Iterable[str]) -> Tuple[str, str]:
    if await responsive(client, model) is not False:
        return model, ""
    for other in candidates:
        if not other or other == model:
            continue
        if await responsive(client, other) is not False:
            return other, (f"{model} is answering too slowly right now (a three-sentence test reply took more than "
                           f"12s) — using {other} instead. Change the agent's model under Agents if you want it back.")
    return model, (f"{model} is answering too slowly right now (a three-sentence test reply took more than 12s) — "
                   "no faster model is configured.")
