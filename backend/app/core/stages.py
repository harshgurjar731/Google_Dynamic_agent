"""Structure for the creation pipelines: stages (named groups of layers drawn as one
timeline row), sublayers (atomic steps inside a layer) and backtracking (a later check
asks to rewind to an earlier, side-effect-free layer).

A stage is only a grouping: execution stays one flat chain. Only layers with
``rewindable=True`` are snapshotted, so only they can be rewind targets.
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional

REWIND_KEY = "_rewind_request"
REPAIR_ISSUES_KEY = "_repair_issues"
REWIND_COUNT_KEY = "_rewind_count"
MAX_REWINDS = 2


class Stage:
    def __init__(self, name: str, label: Optional[str] = None, detail: Optional[str] = None,
                 layers: Optional[List[Any]] = None):
        self.name = name
        self.label = label or name.replace("_", " ").title()
        self.detail = detail
        self.layers = list(layers or [])

    def describe(self) -> Dict[str, Any]:
        return {"name": self.name, "label": self.label, "detail": self.detail, "stage": True, "hidden": False,
                "children": [layer.describe() for layer in self.layers]}


def _cut(text: Optional[str], n: int) -> Optional[str]:
    if text is None:
        return None
    text = str(text)
    return text if len(text) <= n else text[: n - 1] + "…"


def emit_sublayer(ctx: Any, parent: str, sub_id: str, state: str, label: Optional[str] = None,
                  summary: Optional[str] = None, detail: Optional[str] = None, ms: Optional[int] = None,
                  error: Optional[str] = None) -> None:
    data: Dict[str, Any] = {"parent": parent, "id": sub_id, "state": state}
    for key, value, n in (("label", label, 160), ("summary", summary, 500), ("detail", detail, 300),
                          ("error", error, 500)):
        if value:
            data[key] = _cut(value, n)
    if ms is not None:
        data["ms"] = ms
    ctx.emit("sublayer", data)


class _Row:
    def __init__(self) -> None:
        self.summary: Optional[str] = None


@asynccontextmanager
async def sublayer(ctx: Any, parent: str, sub_id: str, label: Optional[str] = None,
                   detail: Optional[str] = None) -> AsyncIterator[_Row]:
    row = _Row()
    started = time.monotonic()
    emit_sublayer(ctx, parent, sub_id, "active", label=label, detail=detail)
    try:
        yield row
    except BaseException as exc:
        emit_sublayer(ctx, parent, sub_id, "failed", label=label, ms=int((time.monotonic() - started) * 1000),
                      error=str(exc) or type(exc).__name__)
        raise
    emit_sublayer(ctx, parent, sub_id, "completed", label=label, summary=row.summary,
                  ms=int((time.monotonic() - started) * 1000))


def request_rewind(ctx: Any, from_layer: str, issues_by_layer: Dict[str, List[str]], reason: str = "") -> bool:
    if int(ctx.metadata.get(REWIND_COUNT_KEY) or 0) >= MAX_REWINDS:
        return False
    issues = {k: [i for i in (v or []) if i] for k, v in (issues_by_layer or {}).items()}
    issues = {k: v for k, v in issues.items() if v}
    if not issues:
        return False
    ctx.metadata[REWIND_KEY] = {"from": from_layer, "issues": issues, "reason": reason}
    return True


def repair_issues_for(ctx: Any, layer: str) -> List[str]:
    store = ctx.metadata.get(REPAIR_ISSUES_KEY) or {}
    issues = store.pop(layer, None) or []
    return list(issues)


def repair_block(issues: Optional[List[str]]) -> str:
    items = [str(i).strip() for i in (issues or []) if i and str(i).strip()]
    if not items:
        return ""
    bullets = "\n".join(f"- {i}" for i in items[:20])
    return ("## PROBLEMS FOUND IN YOUR PREVIOUS DESIGN — FIX EVERY ONE\n"
            "Checks that ran after your earlier answer found these problems. Produce a new answer that fixes "
            "every one of them while keeping everything that was already right.\n" + bullets)
