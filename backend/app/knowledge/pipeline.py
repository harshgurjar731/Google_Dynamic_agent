"""The contract build layers use to read guidance.

Render a view's block, record which refs a decision used, and persist the usage after
the build. Without a guidance pack it does nothing, so prompts are byte-for-byte
unchanged. Refs a model invents are dropped. Mirrors ``app.process.pipeline``.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional

from app.config import settings
from app.knowledge import retrieval

logger = logging.getLogger(__name__)

CONTEXT_KEY = "guidance_context"
USAGE_KEY = "_guidance_usage"


def active(ctx: Any) -> Optional[Dict[str, Any]]:
    pack = (getattr(ctx, "metadata", None) or {}).get(CONTEXT_KEY)
    return pack if isinstance(pack, dict) and pack.get("enabled") and pack.get("items") else None


def items(ctx: Any) -> List[Dict[str, Any]]:
    pack = active(ctx)
    return list(pack["items"]) if pack else []


def block(ctx: Any, view: str, focus: Any = None) -> str:
    pack = active(ctx)
    if not pack:
        return ""
    try:
        text = retrieval.render(pack, view, limit=int(settings.GUIDANCE_VIEW_SIZE), focus=focus)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Guidance block for %s failed: %s", view, exc)
        return ""
    return "\n\n" + text if text else ""


def _usage(ctx: Any) -> Dict[str, List[Dict[str, Any]]]:
    return ctx.metadata.setdefault(USAGE_KEY, {})


def _clean_ref(r: Any) -> Optional[str]:
    if isinstance(r, dict):
        r = r.get("ref")
    if not isinstance(r, str):
        return None
    return r.strip().strip("[]").strip() or None


def record_refs(ctx: Any, layer: str, data: Any, target: Optional[str] = None) -> List[Dict[str, Any]]:
    pack = active(ctx)
    if not pack or not isinstance(data, dict):
        return []
    known = pack.get("refs") or {}
    bucket = _usage(ctx).setdefault(layer, [])
    seen = {(e["ref"], e.get("target")) for e in bucket}
    out = []
    for raw in data.get("guidance_refs") or []:
        r = _clean_ref(raw)
        if not r or r not in known or (r, target) in seen:
            continue
        seen.add((r, target))
        info = known[r]
        entry = {"ref": r, "item_id": info["id"], "title": info.get("title"), "strength": info.get("strength"),
                 "category": info.get("category"), "concept_id": info.get("concept_id"), "target": target,
                 "how": "cited"}
        bucket.append(entry)
        out.append(entry)
    return out


def record_applied(ctx: Any, layer: str, item_ids: Iterable[int], how: str, target: Optional[str] = None) -> None:
    pack = active(ctx)
    if not pack:
        return
    by_id = {v["id"]: (k, v) for k, v in (pack.get("refs") or {}).items()}
    bucket = _usage(ctx).setdefault(layer, [])
    for iid in item_ids or []:
        if iid not in by_id:
            continue
        r, info = by_id[iid]
        bucket.append({"ref": r, "item_id": iid, "title": info.get("title"), "strength": info.get("strength"),
                       "category": info.get("category"), "concept_id": info.get("concept_id"), "target": target,
                       "how": how})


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
        rows = []
        for layer, entries in all_usage(ctx).items():
            for e in entries:
                if target is not None and e.get("target") not in (target, None):
                    continue
                rows.append({"document_id": e["item_id"], "concept_id": e.get("concept_id"),
                             "subject_type": subject_type, "subject_id": subject_id, "subject_name": subject_name,
                             "layer": layer, "element": e["ref"], "how": e.get("how") or ""})
        if not rows:
            return 0
        n = store.record_usage(rows, "guidance")
        if target is None:
            store.bump_stats({r["document_id"] for r in rows}, "used")
        return n
    except Exception as exc:  # noqa: BLE001
        logger.warning("Guidance usage not recorded: %s", exc)
        return 0
