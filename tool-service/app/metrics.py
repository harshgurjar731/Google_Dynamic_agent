"""In-process counters and timing summaries, exposed at GET /metrics.

There is no metrics backend: values are per process and reset on restart.
They answer the questions behind model and prompt changes — first-pass rate,
attempts per tool, dominant fault classes, latency and tokens per route.
"""
from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

_lock = threading.Lock()
_counters: defaultdict[str, float] = defaultdict(int)
_timings: dict[str, dict[str, float]] = {}


def incr(name: str, amount: float = 1) -> None:
    with _lock:
        _counters[name] += amount


def observe(name: str, value: float) -> None:
    with _lock:
        t = _timings.setdefault(name, {"count": 0, "sum": 0.0, "max": 0.0})
        t["count"] += 1
        t["sum"] += float(value)
        t["max"] = max(t["max"], float(value))


def snapshot() -> dict[str, Any]:
    with _lock:
        timings = {
            k: {**v, "mean": (v["sum"] / v["count"]) if v["count"] else 0.0}
            for k, v in _timings.items()
        }
        return {"counters": dict(_counters), "timings": timings}


def reset() -> None:
    with _lock:
        _counters.clear()
        _timings.clear()
