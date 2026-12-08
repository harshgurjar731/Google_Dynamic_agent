"""The process-knowledge contract every pipeline layer goes through.

``block`` renders a layer's view, ``record``/``record_refs`` note what the layer used,
and ``persist`` writes the usage and annotates the built subject. All of them do
nothing when the feature is off, so prompts stay byte-for-byte the same. Mirrored by
``app.knowledge.pipeline``.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional

from app.process import context

logger = logging.getLogger(__name__)

CONTEXT_KEY = "process_context"
USAGE_KEY = "_process_usage"
_HOW_MAX = 400


def active(ctx: Any) -> Optional[Dict[str, Any]]:
    pc = (getattr(ctx, "metadata", None) or {}).get(CONTEXT_KEY)
    return pc if isinstance(pc, dict) and pc.get("enabled") and pc.get("documents") else None


def block(ctx: Any, view: str, focus: Any = None, refs: bool = True, extra_instruction: str = "") -> str:
    pc = active(ctx)
    if not pc:
        return ""
    try:
        text = context.render(pc, view, focus)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Process block for %s failed: %s", view, exc)
        return ""
    if not text:
        return ""
    return "\n\n" + text + (context.refs_instruction(extra_instruction) if refs else "")


def _usage(ctx: Any) -> Dict[str, List[Dict[str, Any]]]:
    return ctx.metadata.setdefault(USAGE_KEY, {})


def _clean(ref: Any) -> Optional[str]:
    if not isinstance(ref, str):
        return None
    return ref.strip().strip("[]").strip() or None


def record(ctx: Any, layer: str, items: Iterable[Any]) -> List[Dict[str, Any]]:
    """``items``: refs as strings or ``{ref, how, target}``. Refs not in the index are dropped."""
    pc = active(ctx)
    if not pc:
        return []
    index = pc.get("refs") or {}
    bucket = _usage(ctx).setdefault(layer, [])
    seen = {(e["ref"], e.get("target"), e.get("how")) for e in bucket}
    out: List[Dict[str, Any]] = []
    for raw in items or []:
        if isinstance(raw, dict):
            ref, how, target = _clean(raw.get("ref")), str(raw.get("how") or "")[:_HOW_MAX], raw.get("target")
        else:
            ref, how, target = _clean(raw), "", None
        if not ref or ref not in index:
            continue
        key = (ref, target, how)
        if key in seen:
            continue
        seen.add(key)
        info = index[ref]
        entry = {"ref": ref, "type": info.get("type"), "label": info.get("label"), "how": how, "target": target,
                 "document_id": info.get("document_id"), "document_version": info.get("document_version"),
                 "concept_id": info.get("concept_id")}
        bucket.append(entry)
        out.append(entry)
    return out


def record_refs(ctx: Any, layer: str, data: Any, target: Optional[str] = None) -> List[Dict[str, Any]]:
    if not active(ctx) or not isinstance(data, dict):
        return []
    items = []
    for raw in data.get("process_refs") or []:
        if isinstance(raw, dict):
            items.append({"ref": raw.get("ref"), "how": raw.get("how"), "target": raw.get("target") or target})
        else:
            items.append({"ref": raw, "how": "", "target": target})
    return record(ctx, layer, items)


def usage_for(ctx: Any, layer: str) -> List[Dict[str, Any]]:
    return list(((getattr(ctx, "metadata", None) or {}).get(USAGE_KEY) or {}).get(layer) or [])


def all_usage(ctx: Any) -> Dict[str, List[Dict[str, Any]]]:
    return dict((getattr(ctx, "metadata", None) or {}).get(USAGE_KEY) or {})


def persist(ctx: Any, subject_type: str, subject_id: Optional[str], subject_name: Optional[str] = None,
            target: Optional[str] = None) -> int:
    pc = active(ctx)
    if not pc:
        return 0
    try:
        from app.process import store

        rows: List[Dict[str, Any]] = []
        for layer, entries in all_usage(ctx).items():
            for e in entries:
                if target is not None and e.get("target") not in (target, None):
                    continue
                how = e.get("how") or ""
                if e.get("target"):
                    how = f"[{e['target']}] {how}".strip()
                rows.append({"document_id": e.get("document_id"), "document_version": e.get("document_version"),
                             "concept_id": e.get("concept_id"), "subject_type": subject_type,
                             "subject_id": subject_id, "subject_name": subject_name, "layer": layer,
                             "element": e["ref"], "how": how})
        concepts: List[str] = []
        for d in pc.get("documents") or []:
            rows.append({"document_id": d.get("id"), "document_version": d.get("version"),
                         "concept_id": d.get("concept_id"), "subject_type": subject_type, "subject_id": subject_id,
                         "subject_name": subject_name, "layer": "process_knowledge", "element": f"document:{d.get('id')}",
                         "how": f"{d.get('role') or 'primary'} document ({pc.get('mode') or 'inventory'})"})
            if d.get("concept_id") and d["concept_id"] not in concepts:
                concepts.append(d["concept_id"])
        if subject_id and concepts:
            try:
                from app.catalog import store as cstore
                from app.catalog.vocab import Predicate

                for cid in concepts:
                    cstore.annotate(subject_type, str(subject_id), Predicate.IMPLEMENTS_PROCESS.value, cid,
                                    source="process")
            except Exception as exc:  # noqa: BLE001
                logger.debug("Process annotation skipped: %s", exc)
        return store.record_usage(rows, "process")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Process usage not recorded: %s", exc)
        return 0
