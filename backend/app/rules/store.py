"""CRUD for rules, rule categories, per-agent rule selections and rule events, plus
the effective rules for a subject through a 5-second cache.

Reads degrade to empty results; writes raise ``RuleError`` with a message for a person.
The cache is per process: an edit reaches another process (the worker) within 5 s.
Always-on rules are never stored as assignments, and targeted rules belong to a person
(the orchestrator never hands them out).
"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func

from app.rules import catalog
from app.rules.models import Rule, RuleAssignment, RuleCategory, RuleEvent

logger = logging.getLogger(__name__)

_EVENTS_PER_SUBJECT = 1000
_CACHE_TTL = 5.0
_CATEGORY_COLORS = ("slate", "red", "orange", "amber", "yellow", "lime", "green", "emerald", "teal", "cyan", "sky",
                    "blue", "indigo", "violet", "purple", "fuchsia", "pink", "rose")


class RuleError(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat() + "Z"


def _session():
    from app.database import SessionLocal

    if SessionLocal is None:
        raise RuleError("The database is unavailable.")
    return SessionLocal()


def _slug(text: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", (text or "").lower())).strip("_")[:60] or "rule"


def _targets(rule: Rule) -> List[str]:
    return [str(t) for t in (rule.targets or []) if t]


def _clean_targets(values: Any) -> Optional[List[str]]:
    if values is None:
        return None
    if isinstance(values, str):
        values = [values]
    out = list(dict.fromkeys(str(v).strip() for v in values if str(v).strip()))
    return out or None


def _rule_dict(rule: Rule) -> Dict[str, Any]:
    rtype = catalog.get_type(rule.type)
    params = catalog.normalise_params(rtype, rule.params) if rtype else dict(rule.params or {})
    targets = [] if rule.always_on else _targets(rule)
    applies = "always" if rule.always_on else ("targeted" if targets else "ai")
    return {
        "id": rule.id, "scope": rule.scope, "type": rule.type, "name": rule.name,
        "description": rule.description or (rtype.description if rtype else ""), "params": params,
        "enforcement": rule.enforcement, "always_on": bool(rule.always_on), "targets": targets, "applies": applies,
        "enabled": bool(rule.enabled), "source": rule.source or "user",
        "summary": catalog.render_summary(rtype, params) if rtype else (rule.description or ""),
        "category": rule.category or (rtype.category if rtype else None),
        "type_category": rtype.category if rtype else None, "icon": rtype.icon if rtype else "Tag",
        "checkpoints": list(rtype.checkpoints) if rtype else [],
        "created_at": _utc_iso(rule.created_at), "updated_at": _utc_iso(rule.updated_at),
    }


# --------------------------------------------------------------------------- cache
_cache: Dict[str, Any] = {"at": 0.0, "rules": None}
_cache_lock = threading.Lock()


def _all_rules_cached() -> List[Dict[str, Any]]:
    now = time.monotonic()
    with _cache_lock:
        if _cache["rules"] is not None and now - _cache["at"] < _CACHE_TTL:
            return _cache["rules"]
    try:
        db = _session()
    except RuleError:
        return []
    try:
        rules = [_rule_dict(r) for r in db.query(Rule).order_by(Rule.scope, Rule.name).all()]
    except Exception as exc:  # noqa: BLE001 - reads degrade to empty
        logger.warning("Could not read rules: %s", exc)
        return []
    finally:
        db.close()
    with _cache_lock:
        _cache["rules"], _cache["at"] = rules, now
    return rules


def _invalidate() -> None:
    with _cache_lock:
        _cache["rules"], _cache["at"] = None, 0.0


# --------------------------------------------------------------------------- rule CRUD
def list_rules(scope: Optional[str] = None) -> List[Dict[str, Any]]:
    return [r for r in _all_rules_cached() if not scope or r["scope"] == scope]


def get_rule(rule_id: str) -> Optional[Dict[str, Any]]:
    return next((r for r in _all_rules_cached() if r["id"] == rule_id), None)


def _validated(type_key: str, enforcement: Optional[str], params: Optional[Dict[str, Any]]):
    rtype = catalog.get_type(type_key)
    if rtype is None:
        raise RuleError(f"Unknown rule type '{type_key}'.")
    enforcement = enforcement or rtype.default_enforcement
    if enforcement not in rtype.enforcements:
        raise RuleError(f"'{rtype.name}' cannot use '{enforcement}'. Choose one of: {', '.join(rtype.enforcements)}.")
    clean = catalog.normalise_params(rtype, params)
    if clean.get("mode") == "regex":
        for pattern in clean.get("patterns") or []:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise RuleError(f"The expression '{pattern}' is not valid: {exc}.")
    return rtype, enforcement, clean


def _checked_category(db, category: Optional[str], rtype: catalog.RuleType) -> Optional[str]:
    if not category or category == rtype.category:
        return None
    if category in catalog.BUILTIN_CATEGORIES:
        return category
    if db.get(RuleCategory, category) is not None:
        return category
    raise RuleError(f"Unknown category '{category}'.")


def create_rule(type: str, name: str, description: str = "", params: Optional[Dict[str, Any]] = None,  # noqa: A002
                enforcement: Optional[str] = None, always_on: bool = False, enabled: bool = True,
                source: str = "user", rule_id: Optional[str] = None, category: Optional[str] = None,
                targets: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    rtype, enforcement, clean = _validated(type, enforcement, params)
    name = (name or "").strip() or rtype.name
    db = _session()
    try:
        base = rule_id or f"{rtype.scope}.{_slug(name)}"
        rid, n = base, 2
        while db.get(Rule, rid) is not None:
            if rule_id:
                raise RuleError(f"A rule with the id '{rule_id}' already exists.")
            rid, n = f"{base}_{n}", n + 1
        row = Rule(id=rid, scope=rtype.scope, type=rtype.key, name=name, description=description or "",
                   params=clean, enforcement=enforcement, always_on=bool(always_on), enabled=bool(enabled),
                   source=source or "user", category=_checked_category(db, category, rtype),
                   targets=None if always_on else _clean_targets(targets))
        db.add(row)
        db.commit()
        db.refresh(row)
        out = _rule_dict(row)
    except RuleError:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise RuleError(f"The rule could not be saved: {exc}")
    finally:
        db.close()
    _invalidate()
    return out


def update_rule(rule_id: str, changes: Dict[str, Any]) -> Dict[str, Any]:
    db = _session()
    try:
        row = db.get(Rule, rule_id)
        if row is None:
            raise RuleError("That rule no longer exists.")
        rtype, enforcement, clean = _validated(row.type, changes.get("enforcement", row.enforcement),
                                               changes.get("params", row.params))
        if "name" in changes and changes["name"] is not None:
            row.name = str(changes["name"]).strip() or row.name
        if "description" in changes and changes["description"] is not None:
            row.description = changes["description"]
        row.params, row.enforcement = clean, enforcement
        if "enabled" in changes and changes["enabled"] is not None:
            row.enabled = bool(changes["enabled"])
        if "always_on" in changes and changes["always_on"] is not None:
            row.always_on = bool(changes["always_on"])
        if "category" in changes:
            row.category = _checked_category(db, changes.get("category"), rtype)
        if "targets" in changes:
            row.targets = _clean_targets(changes.get("targets"))
        if row.always_on:
            row.targets = None
            db.query(RuleAssignment).filter(RuleAssignment.rule_id == row.id).delete(synchronize_session=False)
        db.commit()
        db.refresh(row)
        out = _rule_dict(row)
    except RuleError:
        db.rollback()
        raise
    finally:
        db.close()
    _invalidate()
    return out


def delete_rule(rule_id: str) -> bool:
    db = _session()
    try:
        row = db.get(Rule, rule_id)
        if row is None:
            return False
        if (row.source or "") == "recommended":
            raise RuleError("Recommended rules can be switched off or edited, but not deleted.")
        db.query(RuleAssignment).filter(RuleAssignment.rule_id == row.id).delete(synchronize_session=False)
        db.delete(row)
        db.commit()
    except RuleError:
        db.rollback()
        raise
    finally:
        db.close()
    _invalidate()
    return True


def replace_rule(rule_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """"Restore default": overwrite the rule with the shipped values."""
    rtype, enforcement, clean = _validated(values.get("type"), values.get("enforcement"), values.get("params"))
    db = _session()
    try:
        row = db.get(Rule, rule_id)
        if row is None:
            raise RuleError("That rule no longer exists.")
        row.type, row.scope = rtype.key, rtype.scope
        row.name = values.get("name") or rtype.name
        row.description = values.get("description") or ""
        row.params, row.enforcement = clean, enforcement
        row.always_on = bool(values.get("always_on", False))
        row.enabled = bool(values.get("enabled", True))
        row.category = None
        row.targets = None
        db.commit()
        db.refresh(row)
        out = _rule_dict(row)
    finally:
        db.close()
    _invalidate()
    return out


def insert_if_missing(values: Dict[str, Any]) -> bool:
    db = _session()
    try:
        exists = db.get(Rule, values.get("id")) is not None
    finally:
        db.close()
    if exists:
        return False
    create_rule(type=values.get("type"), name=values.get("name") or "", description=values.get("description") or "",
                params=values.get("params"), enforcement=values.get("enforcement"),
                always_on=bool(values.get("always_on", False)), enabled=bool(values.get("enabled", True)),
                source="recommended", rule_id=values.get("id"), category=values.get("category"))
    return True


# --------------------------------------------------------------------------- categories
def _category_dict(c: RuleCategory, count: int) -> Dict[str, Any]:
    return {"id": c.id, "name": c.name, "description": c.description or "", "color": c.color or "slate",
            "icon": c.icon or "Tag", "builtin": False, "scope": c.scope, "rule_types": list(c.rule_types or []),
            "default_enforcement": c.default_enforcement, "default_applies": c.default_applies or "always",
            "rules": count, "created_at": _utc_iso(c.created_at)}


def list_categories() -> List[Dict[str, Any]]:
    rules = _all_rules_cached()
    counts: Dict[str, int] = {}
    for r in rules:
        counts[r["category"]] = counts.get(r["category"], 0) + 1
    out: List[Dict[str, Any]] = []
    for cid, meta in catalog.BUILTIN_CATEGORIES.items():
        types = [t for t in catalog.RULE_TYPES.values() if t.category == cid]
        out.append({"id": cid, **meta, "builtin": True, "rule_types": [t.key for t in types],
                    "scopes": sorted({t.scope for t in types}), "rules": counts.get(cid, 0)})
    try:
        db = _session()
        try:
            for c in db.query(RuleCategory).order_by(RuleCategory.name).all():
                out.append(_category_dict(c, counts.get(c.id, 0)))
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read rule categories: %s", exc)
    return out


def _checked_category_config(data: Dict[str, Any]) -> Dict[str, Any]:
    scope = data.get("scope") or "both"
    if scope not in ("agent", "workflow", "both"):
        raise RuleError("The scope must be agent, workflow or both.")
    types = [str(t) for t in (data.get("rule_types") or [])]
    for t in types:
        rt = catalog.get_type(t)
        if rt is None or (scope != "both" and rt.scope != scope):
            raise RuleError(f"'{t}' is not a {scope if scope != 'both' else ''} rule type.".replace("  ", " "))
    enforcement = data.get("default_enforcement") or None
    if enforcement and enforcement not in catalog.ENFORCEMENTS:
        raise RuleError(f"Unknown enforcement '{enforcement}'.")
    applies = data.get("default_applies") or "always"
    if applies not in ("always", "ai"):
        raise RuleError("Default applies must be always or ai.")
    return {"scope": scope, "rule_types": types, "default_enforcement": enforcement, "default_applies": applies}


def create_category(name: str, description: str = "", color: str = "slate", icon: str = "Tag",
                    **config: Any) -> Dict[str, Any]:
    name = (name or "").strip()
    if not name:
        raise RuleError("Give the category a name.")
    cfg = _checked_category_config(config)
    db = _session()
    try:
        if name.lower() in {m["name"].lower() for m in catalog.BUILTIN_CATEGORIES.values()} or \
                db.query(RuleCategory).filter(func.lower(RuleCategory.name) == name.lower()).first() is not None:
            raise RuleError(f"A category named '{name}' already exists.")
        base, cid, n = f"custom_{_slug(name)}", f"custom_{_slug(name)}", 2
        while db.get(RuleCategory, cid) is not None:
            cid, n = f"{base}_{n}", n + 1
        row = RuleCategory(id=cid, name=name, description=description or "",
                           color=color if color in _CATEGORY_COLORS else "slate", icon=icon or "Tag", **cfg)
        db.add(row)
        db.commit()
        db.refresh(row)
        out = _category_dict(row, 0)
    finally:
        db.close()
    _invalidate()
    return out


def update_category(category_id: str, changes: Dict[str, Any]) -> Dict[str, Any]:
    if category_id in catalog.BUILTIN_CATEGORIES:
        raise RuleError("Built-in categories cannot be changed.")
    db = _session()
    try:
        row = db.get(RuleCategory, category_id)
        if row is None:
            raise RuleError("That category no longer exists.")
        if changes.get("name"):
            name = str(changes["name"]).strip()
            clash = db.query(RuleCategory).filter(func.lower(RuleCategory.name) == name.lower(),
                                                  RuleCategory.id != row.id).first()
            if clash is not None:
                raise RuleError(f"A category named '{name}' already exists.")
            row.name = name
        if "description" in changes:
            row.description = changes.get("description") or ""
        if "color" in changes:
            row.color = changes["color"] if changes.get("color") in _CATEGORY_COLORS else "slate"
        if "icon" in changes:
            row.icon = changes.get("icon") or "Tag"
        if any(k in changes for k in ("scope", "rule_types", "default_enforcement", "default_applies")):
            cfg = _checked_category_config({"scope": changes.get("scope", row.scope),
                                            "rule_types": changes.get("rule_types", row.rule_types),
                                            "default_enforcement": changes.get("default_enforcement",
                                                                               row.default_enforcement),
                                            "default_applies": changes.get("default_applies", row.default_applies)})
            for k, v in cfg.items():
                setattr(row, k, v)
        db.commit()
        db.refresh(row)
        count = db.query(func.count(Rule.id)).filter(Rule.category == row.id).scalar() or 0
        out = _category_dict(row, int(count))
    finally:
        db.close()
    _invalidate()
    return out


def delete_category(category_id: str) -> bool:
    if category_id in catalog.BUILTIN_CATEGORIES:
        raise RuleError("Built-in categories cannot be deleted.")
    db = _session()
    try:
        row = db.get(RuleCategory, category_id)
        if row is None:
            return False
        for r in db.query(Rule).filter(Rule.category == category_id).all():
            r.category = None  # back to the type's own category
        db.delete(row)
        db.commit()
    finally:
        db.close()
    _invalidate()
    return True


# --------------------------------------------------------------------------- effective rules
def effective_rules(scope: str, selected_ids: Optional[Iterable[str]] = None,
                    subject_id: Optional[str] = None) -> List[Dict[str, Any]]:
    selected = set(selected_ids or [])
    out = []
    for r in _all_rules_cached():
        if r["scope"] != scope or not r["enabled"]:
            continue
        if r["always_on"] or r["id"] in selected or (subject_id and subject_id in r["targets"]):
            out.append(r)
    return out


def selectable_rules(scope: str) -> List[Dict[str, Any]]:
    return [r for r in _all_rules_cached()
            if r["scope"] == scope and r["enabled"] and not r["always_on"] and not r["targets"]]


def always_on_rules(scope: str) -> List[Dict[str, Any]]:
    return [r for r in _all_rules_cached() if r["scope"] == scope and r["enabled"] and r["always_on"]]


# --------------------------------------------------------------------------- agent selections
def agent_assignments(agent_id: str) -> List[Dict[str, Any]]:
    try:
        db = _session()
    except RuleError:
        return []
    try:
        rows = db.query(RuleAssignment).filter(RuleAssignment.agent_id == agent_id).all()
        return [{"rule_id": a.rule_id, "source": a.source or "user", "reason": a.reason or ""} for a in rows]
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read rule assignments for %s: %s", agent_id, exc)
        return []
    finally:
        db.close()


def rules_for_agent(agent_id: Optional[str]) -> List[Dict[str, Any]]:
    selected = [a["rule_id"] for a in agent_assignments(agent_id)] if agent_id else []
    return effective_rules("agent", selected, subject_id=agent_id)


def agent_rule_entries(agent_id: str) -> List[Dict[str, Any]]:
    assigned = {a["rule_id"]: a for a in agent_assignments(agent_id)}
    out = []
    for r in rules_for_agent(agent_id):
        if r["always_on"]:
            applied_by, reason = "always", ""
        elif agent_id in r["targets"]:
            applied_by, reason = "targeted", ""
        else:
            a = assigned.get(r["id"]) or {}
            applied_by, reason = (a.get("source") or "user"), a.get("reason") or ""
        out.append({**r, "applied_by": applied_by, "reason": reason})
    return out


def set_agent_rules(agent_id: str, selection: Optional[Iterable[Any]], default_source: str = "user") -> List[Dict[str, Any]]:
    selectable = {r["id"] for r in selectable_rules("agent")}
    items: Dict[str, Dict[str, Any]] = {}
    for item in selection or []:
        if isinstance(item, str):
            item = {"rule_id": item}
        rid = (item or {}).get("rule_id") or (item or {}).get("id")
        if rid in selectable and rid not in items:
            items[rid] = {"source": item.get("source") or default_source, "reason": str(item.get("reason") or "")[:500]}
    db = _session()
    try:
        db.query(RuleAssignment).filter(RuleAssignment.agent_id == agent_id).delete(synchronize_session=False)
        for rid, meta in items.items():
            db.add(RuleAssignment(agent_id=agent_id, rule_id=rid, source=meta["source"], reason=meta["reason"]))
        db.commit()
    finally:
        db.close()
    return agent_rule_entries(agent_id)


# --------------------------------------------------------------------------- events
def record_events(events: Iterable[Dict[str, Any]]) -> int:
    events = [e for e in (events or []) if e]
    if not events:
        return 0
    try:
        db = _session()
    except RuleError:
        return 0
    try:
        for e in events:
            db.add(RuleEvent(rule_id=e.get("rule_id"), rule_name=e.get("rule_name") or e.get("rule") or "",
                             scope=e.get("scope") or "agent", subject_id=e.get("subject_id"),
                             checkpoint=e.get("checkpoint") or "run", outcome=e.get("outcome") or "passed",
                             message=str(e.get("message") or "")[:2000], detail=e.get("detail"),
                             conversation_id=e.get("conversation_id"), execution_id=e.get("execution_id"),
                             step_id=e.get("step_id")))
        db.commit()
        return len(events)
    except Exception as exc:  # noqa: BLE001 - best effort
        db.rollback()
        logger.warning("Could not record rule events: %s", exc)
        return 0
    finally:
        db.close()


def _event_dict(e: RuleEvent) -> Dict[str, Any]:
    return {"id": e.id, "rule_id": e.rule_id, "rule_name": e.rule_name, "scope": e.scope, "subject_id": e.subject_id,
            "checkpoint": e.checkpoint, "outcome": e.outcome, "message": e.message, "detail": e.detail,
            "conversation_id": e.conversation_id, "execution_id": e.execution_id, "step_id": e.step_id,
            "created_at": _utc_iso(e.created_at)}


def list_events(scope: Optional[str] = None, subject_id: Optional[str] = None, rule_id: Optional[str] = None,
                outcome: Optional[str] = None, include_passed: bool = False, limit: int = 100) -> List[Dict[str, Any]]:
    try:
        db = _session()
    except RuleError:
        return []
    try:
        q = db.query(RuleEvent)
        if scope:
            q = q.filter(RuleEvent.scope == scope)
        if subject_id:
            q = q.filter(RuleEvent.subject_id == subject_id)
        if rule_id:
            q = q.filter(RuleEvent.rule_id == rule_id)
        if outcome:
            q = q.filter(RuleEvent.outcome == outcome)
        elif not include_passed:
            q = q.filter(RuleEvent.outcome != "passed")
        rows = q.order_by(RuleEvent.created_at.desc(), RuleEvent.id.desc()).limit(max(1, min(int(limit or 100), 500))).all()
        return [_event_dict(e) for e in rows]
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read rule events: %s", exc)
        return []
    finally:
        db.close()


def agent_activity(agent_id: str) -> Dict[str, Any]:
    events = list_events(scope="agent", subject_id=agent_id, include_passed=True, limit=500)
    per_rule: Dict[str, Dict[str, Any]] = {}
    for e in events:
        key = e["rule_id"] or e["rule_name"]
        row = per_rule.setdefault(key, {"rule_id": e["rule_id"], "rule_name": e["rule_name"], "counts": {},
                                        "last": e})
        row["counts"][e["outcome"]] = row["counts"].get(e["outcome"], 0) + 1
    return {"rules": list(per_rule.values()), "recent": events[:10]}


def rule_usage() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    try:
        db = _session()
    except RuleError:
        return out
    try:
        for rid, n in db.query(RuleAssignment.rule_id, func.count(RuleAssignment.id)).group_by(RuleAssignment.rule_id):
            out.setdefault(rid, {"agents": 0})["agents"] = int(n)
        since = _now() - timedelta(days=7)
        for rid, oc, n in (db.query(RuleEvent.rule_id, RuleEvent.outcome, func.count(RuleEvent.id))
                           .filter(RuleEvent.created_at >= since, RuleEvent.rule_id.isnot(None))
                           .group_by(RuleEvent.rule_id, RuleEvent.outcome)):
            out.setdefault(rid, {"agents": 0})[oc] = int(n)
        for r in _all_rules_cached():
            if r["targets"]:
                out.setdefault(r["id"], {"agents": 0})["targets"] = len(r["targets"])
        return out
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not compute rule usage: %s", exc)
        return out
    finally:
        db.close()


def prune_events() -> int:
    try:
        db = _session()
    except RuleError:
        return 0
    removed = 0
    try:
        subjects = [s for (s,) in db.query(RuleEvent.subject_id).group_by(RuleEvent.subject_id)
                    .having(func.count(RuleEvent.id) > _EVENTS_PER_SUBJECT).all()]
        for s in subjects:
            q = db.query(RuleEvent.id).filter(RuleEvent.subject_id == s).order_by(RuleEvent.id.desc())
            keep_after = q.offset(_EVENTS_PER_SUBJECT - 1).limit(1).scalar()
            if keep_after is not None:
                removed += db.query(RuleEvent).filter(RuleEvent.subject_id == s, RuleEvent.id < keep_after).delete(
                    synchronize_session=False)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("Could not prune rule events: %s", exc)
    finally:
        db.close()
    return removed
