"""Per-model answer-speed tracking (a copy of the backend's ``core/model_speed.py``;
the services deploy separately): hedging decisions and a breaker that moves a model
that keeps losing to the back of the order for 15 minutes. Stats are per process;
a success resets the strikes."""
from __future__ import annotations

import logging
import threading
import time
from typing import Dict

logger = logging.getLogger(__name__)

STRIKES = 2
OPEN_SECONDS = 900.0
_PRIOR_SLOW = 90.0
_PRIOR_FAST = 12.0

_lock = threading.Lock()
_stats: Dict[str, Dict[str, float]] = {}


def _prior(model: str) -> float:
    return _PRIOR_SLOW if "large" in (model or "").lower() else _PRIOR_FAST


def expected(model: str) -> float:
    with _lock:
        s = _stats.get(model)
        return s["ewma"] if s and s.get("ewma") is not None else _prior(model)


def record(model: str, seconds: float) -> None:
    with _lock:
        s = _stats.setdefault(model, {"ewma": None, "strikes": 0, "open_until": 0.0})
        s["ewma"] = seconds if s["ewma"] is None else 0.6 * s["ewma"] + 0.4 * seconds
        s["strikes"] = 0


def strike(model: str, seconds: float, why: str = "") -> bool:
    with _lock:
        s = _stats.setdefault(model, {"ewma": None, "strikes": 0, "open_until": 0.0})
        old = s["ewma"] if s["ewma"] is not None else _prior(model)
        s["ewma"] = max(old, 0.6 * old + 0.4 * seconds)
        s["strikes"] += 1
        if s["strikes"] >= STRIKES:
            s["open_until"] = time.monotonic() + OPEN_SECONDS
            s["strikes"] = 0
            logger.warning("Model %s is answering slowly (%s) — using the fallback model for the next 15 min", model, why or f"{seconds:.0f}s")
            return True
        return False


def skipped(model: str) -> bool:
    with _lock:
        s = _stats.get(model)
        return bool(s and s.get("open_until", 0.0) > time.monotonic())


def reset() -> None:
    with _lock:
        _stats.clear()
