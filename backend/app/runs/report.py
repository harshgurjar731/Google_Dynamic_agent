"""The planning report of a run, built from its event log in a single pass.

Covers each layer's start, end, duration, outcome and sublayers; every decision with its
wait and who answered; rewinds; model and tool calls by kind and model; and errors. It
works for live, finished and replayed runs alike. Waiting for a person is reported
separately from working time.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any, Dict, List, Optional


def _parse(value: Any) -> Any:
    if isinstance(value, str):
        import json

        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _ms(iso: Optional[str]) -> Optional[int]:
    if not iso:
        return None
    try:
        return int(datetime.fromisoformat(str(iso).rstrip("Z")).timestamp() * 1000)
    except ValueError:
        return None


def _flatten(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The manifest in display order: stages before their layers, concurrent groups included."""
    out: List[Dict[str, Any]] = []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        if e.get("stage"):
            out.append({**{k: v for k, v in e.items() if k != "children"}, "kind": "stage"})
            for child in _flatten(e.get("children") or []):
                out.append({**child, "stage_name": child.get("stage_name") or e.get("name")})
        elif e.get("concurrent"):
            out.append({**{k: v for k, v in e.items() if k != "concurrent"}, "kind": "group"})
            for child in e.get("concurrent") or []:
                out.append({**child, "kind": "layer", "group": e.get("name")})
        else:
            out.append({**e, "kind": "layer"})
    return out


def build_report(summary: Dict[str, Any], events: List[Dict[str, Any]]) -> Dict[str, Any]:
    layers: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    decisions: Dict[str, Dict[str, Any]] = {}
    rewinds: List[Dict[str, Any]] = []
    calls: Counter = Counter()
    models: Counter = Counter()
    errors: List[Dict[str, Any]] = []
    event_counts: Counter = Counter()
    first_at: Optional[int] = None
    last_at: Optional[int] = None
    timed = False
    rounds = 0

    def row(name: str, **defaults: Any) -> Dict[str, Any]:
        if name not in layers:
            layers[name] = {"name": name, "label": defaults.get("label") or name, "kind": defaults.get("kind", "layer"),
                            "state": "pending", "runs": 0, "started_at": None, "ended_at": None, "ms": None,
                            "summary": None, "error": None, "sublayers": [], **{k: v for k, v in defaults.items()
                                                                               if k not in ("label", "kind")}}
            order.append(name)
        return layers[name]

    for ev in events or []:
        name = ev.get("event")
        data = _parse(ev.get("data"))
        at = ev.get("at")
        event_counts[name] += 1
        if isinstance(at, (int, float)):
            timed = True
            first_at = at if first_at is None else min(first_at, at)
            last_at = at if last_at is None else max(last_at, at)
        if not isinstance(data, dict):
            data = {"value": data}
        if name == "pipeline":
            for entry in _flatten(data.get("layers") or []):
                row(entry.get("name"), label=entry.get("label"), kind=entry.get("kind"), detail=entry.get("detail"),
                    hidden=entry.get("hidden", False), group=entry.get("group"), stage_name=entry.get("stage_name"))
        elif name == "layer":
            r = row(data.get("name"), label=data.get("label"))
            state = data.get("state")
            if state == "active":
                r["runs"] += 1
                r["started_at"], r["ended_at"], r["ms"] = at, None, None
                r["error"] = None
            else:
                r["ended_at"] = at
                if data.get("ms") is not None:
                    r["ms"] = data["ms"]
                elif at is not None and r["started_at"] is not None:
                    r["ms"] = at - r["started_at"]
                if data.get("summary"):
                    r["summary"] = data["summary"]
                if data.get("error"):
                    r["error"] = data["error"]
            r["state"] = state
        elif name == "sublayer":
            parent = row(data.get("parent"))
            sub = next((s for s in parent["sublayers"] if s["id"] == data.get("id")), None)
            if sub is None:
                sub = {"id": data.get("id"), "label": data.get("label") or data.get("id"), "state": None,
                       "started_at": None, "ms": None, "summary": None, "error": None}
                parent["sublayers"].append(sub)
            sub["state"] = data.get("state")
            for k in ("label", "summary", "error", "detail"):
                if data.get(k):
                    sub[k] = data[k]
            if data.get("state") == "active":
                sub["started_at"] = at
            if data.get("ms") is not None:
                sub["ms"] = data["ms"]
            elif at is not None and sub["started_at"] is not None and data.get("state") != "active":
                sub["ms"] = at - sub["started_at"]
        elif name == "rewind":
            rounds += 1
            rewinds.append({"round": data.get("round", rounds), "to": data.get("to"), "from": data.get("from"),
                            "reason": data.get("reason"), "at": at})
        elif name == "decision_required":
            decisions[data.get("id")] = {"id": data.get("id"), "kind": data.get("kind"),
                                         "title": data.get("title") or data.get("question"),
                                         "options": data.get("options"), "default": data.get("default"),
                                         "asked_at": at, "answered_at": None, "by": None, "choice": None,
                                         "waited_ms": None, "extended": 0}
        elif name == "decision_extended":
            d = decisions.get(data.get("id"))
            if d is not None:
                d["extended"] += 1
        elif name == "decision_made":
            d = decisions.setdefault(data.get("id"), {"id": data.get("id"), "kind": data.get("kind"), "asked_at": None,
                                                      "extended": 0})
            d.update({"answered_at": at, "by": data.get("by"), "choice": data.get("choice")})
            if at is not None and d.get("asked_at") is not None:
                d["waited_ms"] = at - d["asked_at"]
        elif name == "step":
            if data.get("state") in (None, "running"):
                kind = data.get("kind") or "call"
                calls[kind] += 1
                if kind in ("model", "llm", "chat") or str(data.get("name", "")).startswith(("gemini", "model")):
                    models[data.get("model") or data.get("name") or "model"] += 1
        elif name in ("error", "fatal_error"):
            errors.append({"event": name, "message": data.get("message") or data.get("error"),
                           "reason": data.get("reason"), "at": at})

    started_ms = first_at or _ms(summary.get("created_at"))
    finished_ms = last_at if summary.get("finished_at") or summary.get("status") != "running" else None
    finished_ms = finished_ms or _ms(summary.get("finished_at"))
    duration = (finished_ms - started_ms) if (finished_ms and started_ms) else None
    waiting = sum(d.get("waited_ms") or 0 for d in decisions.values())
    working = (duration - waiting) if duration is not None else None

    rows = [layers[n] for n in order if n]
    for r in rows:
        r["offset_ms"] = (r["started_at"] - started_ms) if (r.get("started_at") and started_ms) else None
        r["elapsed_ms"] = r["ms"]
    counts = Counter(r["state"] for r in rows if r.get("kind") == "layer")

    return {
        "run": summary,
        "timed": timed,
        "started_at": started_ms,
        "finished_at": finished_ms,
        "duration_ms": duration,
        "waiting_ms": waiting,
        "working_ms": working,
        "layers": rows,
        "layer_counts": dict(counts),
        "decisions": list(decisions.values()),
        "rewinds": rewinds,
        "calls": [{"kind": k, "count": c} for k, c in calls.most_common()],
        "models": [{"model": k, "count": c} for k, c in models.most_common()],
        "errors": errors,
        "event_counts": dict(event_counts.most_common()),
    }
