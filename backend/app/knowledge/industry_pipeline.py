"""The per-run contract planning layers and code generation use to read industry knowledge.

Mirrors ``app.process.pipeline`` and ``app.knowledge.pipeline``, so a prompt is
byte-for-byte unchanged when the run has no industry pack. ``attach`` keeps an existing
usage dict, so usage recorded by an early ``ensure`` survives the layer re-resolving.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional

from app.knowledge import industry

logger = logging.getLogger(__name__)

CONTEXT_KEY = "industry_context"
USAGE_KEY = "_industry_usage"
SOURCE_TYPE = "industry"


def active(ctx: Any) -> Optional[Dict[str, Any]]:
    pack = (getattr(ctx, "metadata", None) or {}).get(CONTEXT_KEY)
    return pack if isinstance(pack, dict) and pack.get("enabled") and pack.get("items") else None


def attach(ctx: Any, pack: Optional[Dict[str, Any]]) -> None:
    if pack is None:
        ctx.metadata.pop(CONTEXT_KEY, None)
        return
    ctx.metadata[CONTEXT_KEY] = pack
    ctx.metadata.setdefault(USAGE_KEY, {})


def block(ctx: Any, view: str, focus: Any = None) -> str:
    pack = active(ctx)
    if not pack:
        return ""
    try:
        text = industry.render(pack, view, focus=focus)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Industry block for %s failed: %s", view, exc)
        return ""
    return "\n\n" + text if text else ""


def _entry(ref: str, info: Dict[str, Any], target: Optional[str], how: str) -> Dict[str, Any]:
    return {"ref": ref, "item_id": info["id"], "title": info.get("title"), "category": info.get("category"),
            "strength": info.get("strength"), "concept_id": info.get("concept_id"), "target": target, "how": how}


def record_refs(ctx: Any, layer: str, data: Any, target: Optional[str] = None) -> List[Dict[str, Any]]:
    pack = active(ctx)
    if not pack or not isinstance(data, dict):
        return []
    known = pack.get("refs") or {}
    bucket = ctx.metadata.setdefault(USAGE_KEY, {}).setdefault(layer, [])
    seen = {(e["ref"], e.get("target")) for e in bucket}
    out = []
    for raw in data.get("industry_refs") or []:
        r = raw.get("ref") if isinstance(raw, dict) else raw
        r = str(r or "").strip().strip("[]").strip()
        if r not in known or (r, target) in seen:
            continue
        seen.add((r, target))
        e = _entry(r, known[r], target, "cited")
        bucket.append(e)
        out.append(e)
    return out


def record_items(ctx: Any, layer: str, refs: Iterable[str], target: Optional[str] = None,
                 how: str = "code") -> None:
    pack = active(ctx)
    if not pack:
        return
    known = pack.get("refs") or {}
    bucket = ctx.metadata.setdefault(USAGE_KEY, {}).setdefault(layer, [])
    seen = {(e["ref"], e.get("target")) for e in bucket}
    for r in refs or []:
        if r in known and (r, target) not in seen:
            seen.add((r, target))
            bucket.append(_entry(r, known[r], target, how))


def all_usage(ctx: Any) -> Dict[str, List[Dict[str, Any]]]:
    return dict((getattr(ctx, "metadata", None) or {}).get(USAGE_KEY) or {})


def used_item_ids(ctx: Any) -> List[int]:
    out: List[int] = []
    for entries in all_usage(ctx).values():
        for e in entries:
            if e["item_id"] not in out:
                out.append(e["item_id"])
    return out


def persist(ctx: Any, subject_type: str, subject_id: Optional[str], subject_name: Optional[str] = None,
            target: Optional[str] = None) -> int:
    from app.knowledge import store

    try:
        rows = [{"document_id": e["item_id"], "concept_id": e.get("concept_id"), "subject_type": subject_type,
                 "subject_id": subject_id, "subject_name": subject_name, "layer": layer, "element": e["ref"],
                 "how": e.get("how") or ""}
                for layer, entries in all_usage(ctx).items() for e in entries
                if target is None or e.get("target") in (target, None)]
        if not rows:
            return 0
        n = store.record_usage(rows, SOURCE_TYPE)
        store.bump_stats({r["document_id"] for r in rows}, "used")
        return n
    except Exception as exc:  # noqa: BLE001
        logger.warning("Industry usage not recorded: %s", exc)
        return 0


def code_items(ctx: Any, text: str) -> List[Dict[str, Any]]:
    if not industry.setting("INDUSTRY_IN_CODEGEN", True):
        return []
    return industry.code_items(active(ctx), text)


def industry_request(ctx: Any) -> Dict[str, Any]:
    req = getattr(ctx, "process_request", None) or {}
    value = req.get("industry") if isinstance(req, dict) else None
    return value if isinstance(value, dict) else {}


async def ensure(ctx: Any, goal: str, concept_ids: Iterable[str]) -> Optional[Dict[str, Any]]:
    pack = active(ctx)
    if pack is not None:
        return pack
    pack = await industry.resolve(getattr(ctx, "client", None), goal, list(concept_ids or []),
                                  mode=industry_request(ctx).get("mode"))
    attach(ctx, pack)
    return pack
