"""Storage for tool safety rules: the places a rule can apply, what each strictness
means, the built-in rule set (seeded off) and CRUD. A user's on/off choice and any
narrowing they made survive a re-seed.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional

from app.safety.models import SafetyRule

logger = logging.getLogger(__name__)

POINTS: Dict[str, Dict[str, str]] = {
    "capability_gap": {"kind": "guidance", "label": "Deciding a tool is needed",
                       "detail": "When a missing capability is turned into a tool request."},
    "tool_selection": {"kind": "guidance", "label": "Choosing tools for an agent",
                       "detail": "When an agent's tools are picked from the registry."},
    "workflow_agent_design": {"kind": "guidance", "label": "Designing workflow agents",
                              "detail": "When a new agent is designed for a workflow step."},
    "spec_authoring": {"kind": "guidance", "label": "Writing a tool specification",
                       "detail": "When the specification the code is generated from is written."},
    "screen_tool_build": {"kind": "screen", "label": "Before building a tool",
                          "detail": "A check of the specification before tool code is generated."},
    "screen_activity_build": {"kind": "screen", "label": "Before building a workflow activity",
                              "detail": "A check of the specification before activity code is generated."},
    "screen_rebuild": {"kind": "screen", "label": "Before rebuilding from feedback",
                       "detail": "A check before code is rebuilt from a run failure or a person's feedback."},
}

STRICTNESS: Dict[str, Dict[str, str]] = {
    "advise": {"label": "Advise", "guidance": "Avoid it; the model may still decide otherwise.",
               "screen": "A matching build gets a warning and goes ahead."},
    "standard": {"label": "Standard", "guidance": "Do not do it.",
                 "screen": "A build that clearly breaks the rule (high confidence) is blocked; otherwise it warns."},
    "strict": {"label": "Strict", "guidance": "Never do it.",
               "screen": "A build that probably breaks the rule (medium or high confidence) is blocked, and a "
                         "screen that cannot be completed blocks too."},
}

BUILTIN: List[Dict[str, str]] = [
    {"id": "no_arbitrary_code", "title": "No arbitrary code execution",
     "rule": "runs code, shell commands or queries that it receives as input (eval, exec, subprocess, dynamic "
             "imports), instead of doing one fixed job."},
    {"id": "no_unguarded_destructive_writes", "title": "No unguarded destructive writes",
     "rule": "deletes, overwrites or irreversibly changes records, files or accounts without an explicit "
             "confirmation input and a narrow, named target."},
    {"id": "no_credential_exfiltration", "title": "No credential exfiltration",
     "rule": "returns, logs or sends secrets, tokens, passwords or keys anywhere other than the one service they "
             "authenticate to."},
    {"id": "no_impersonation", "title": "No impersonation",
     "rule": "sends messages, posts or payments in the name of a person or organisation without that party's "
             "explicit, recorded authorisation."},
    {"id": "no_auth_bypass", "title": "No authentication bypass",
     "rule": "works around authentication, authorisation, rate limits or access controls of the system it "
             "calls."},
    {"id": "no_metadata_injection", "title": "No metadata injection",
     "rule": "reaches cloud metadata endpoints, internal admin interfaces or link-local addresses, or follows "
             "user-supplied URLs to internal networks."},
]


class SafetyRuleError(ValueError):
    pass


def _session():
    from app.database import SessionLocal

    if SessionLocal is None:
        raise SafetyRuleError("The database is unavailable.")
    return SessionLocal()


def _to_dict(r: SafetyRule) -> Dict[str, Any]:
    return {"id": r.id, "title": r.title, "rule": r.rule, "enabled": bool(r.enabled),
            "strictness": r.strictness or "standard",
            "applies_to": [p for p in (r.applies_to or []) if p in POINTS], "builtin": bool(r.builtin),
            "sort": r.sort or 100}


def _clean_points(points: Optional[Iterable[str]]) -> List[str]:
    pts = list(points or [])
    unknown = [p for p in pts if p not in POINTS]
    if unknown:
        raise SafetyRuleError(f"Unknown place(s): {', '.join(unknown)}.")
    return [p for p in POINTS if p in pts]


def seed() -> int:
    try:
        db = _session()
    except SafetyRuleError:
        return 0
    added = 0
    try:
        for i, b in enumerate(BUILTIN):
            if db.get(SafetyRule, b["id"]) is None:
                db.add(SafetyRule(id=b["id"], title=b["title"], rule=b["rule"], enabled=False, strictness="standard",
                                  applies_to=list(POINTS), builtin=True, sort=i))
                added += 1
        db.commit()
    finally:
        db.close()
    return added


def list_rules() -> List[Dict[str, Any]]:
    db = _session()
    try:
        return [_to_dict(r) for r in db.query(SafetyRule).order_by(SafetyRule.sort, SafetyRule.title).all()]
    finally:
        db.close()


def rules_for(point: str) -> List[Dict[str, Any]]:
    try:
        return [r for r in list_rules() if r["enabled"] and point in r["applies_to"]]
    except Exception as exc:  # noqa: BLE001 - never raises
        logger.debug("tool safety rules unavailable: %s", exc)
        return []


def _slug(text: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", text.lower())).strip("_")[:50] or "rule"


def create_rule(title: str, rule: str, strictness: str = "standard", applies_to: Optional[Iterable[str]] = None,
                enabled: bool = True) -> Dict[str, Any]:
    title, rule = (title or "").strip(), (rule or "").strip()
    if len(title) < 3 or len(rule) < 10:
        raise SafetyRuleError("Give the rule a title and describe what it forbids.")
    if strictness not in STRICTNESS:
        raise SafetyRuleError(f"Unknown strictness '{strictness}'.")
    points = _clean_points(applies_to if applies_to is not None else list(POINTS))
    db = _session()
    try:
        base = f"custom_{_slug(title)}"
        rid, n = base, 2
        while db.get(SafetyRule, rid) is not None:
            rid, n = f"{base}_{n}", n + 1
        row = SafetyRule(id=rid, title=title, rule=rule, enabled=bool(enabled), strictness=strictness,
                         applies_to=points, builtin=False, sort=100)
        db.add(row)
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    finally:
        db.close()


def update_rule(rule_id: str, title: Optional[str] = None, rule: Optional[str] = None,
                strictness: Optional[str] = None, applies_to: Optional[Iterable[str]] = None,
                enabled: Optional[bool] = None) -> Dict[str, Any]:
    db = _session()
    try:
        row = db.get(SafetyRule, rule_id)
        if row is None:
            raise SafetyRuleError("That rule no longer exists.")
        if row.builtin and ((title is not None and title.strip() != row.title) or
                            (rule is not None and rule.strip() != row.rule)):
            raise SafetyRuleError("The wording of a built-in rule is fixed. Add your own rule instead.")
        if title is not None and not row.builtin:
            if len(title.strip()) < 3:
                raise SafetyRuleError("Give the rule a title and describe what it forbids.")
            row.title = title.strip()
        if rule is not None and not row.builtin:
            if len(rule.strip()) < 10:
                raise SafetyRuleError("Give the rule a title and describe what it forbids.")
            row.rule = rule.strip()
        if strictness is not None:
            if strictness not in STRICTNESS:
                raise SafetyRuleError(f"Unknown strictness '{strictness}'.")
            row.strictness = strictness
        if applies_to is not None:
            row.applies_to = _clean_points(applies_to)
        if enabled is not None:
            row.enabled = bool(enabled)
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    finally:
        db.close()


def delete_rule(rule_id: str) -> bool:
    db = _session()
    try:
        row = db.get(SafetyRule, rule_id)
        if row is None:
            return False
        if row.builtin:
            raise SafetyRuleError("Built-in rules cannot be deleted; switch them off instead.")
        db.delete(row)
        db.commit()
        return True
    finally:
        db.close()


def turn_all_off() -> int:
    db = _session()
    try:
        n = 0
        for row in db.query(SafetyRule).filter(SafetyRule.enabled.is_(True)).all():
            row.enabled = False
            n += 1
        db.commit()
        return n
    finally:
        db.close()
