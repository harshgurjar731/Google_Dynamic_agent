"""Decides an agent archetype without a model call wherever the facts allow.

Tiers, highest first: (1) invariants, (2) the process document, (3) guidance of strength
must/avoid, (4) built-in execution-profile rules, (5) guidance should/may, (6) the
model, (7) the default. A partial carries only the fields its tier decides; partials are
composed lowest first, so a higher tier overrides only what it states.
"""
from __future__ import annotations

import copy
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.catalog.vocab import COSTLY_REVERSIBILITY, WRITING_AUTHORITIES
from app.core.specs import ArchetypeSpec, OversightSpec

PATTERNS = ("tool_using_react", "planner_executor", "reflective", "multi_agent")
TYPES = ("task", "goal", "conversational")
_SUB_TYPES: Dict[str, Tuple[str, List[str]]] = {
    "task": ("task", []),
    "goal": ("goal", ["planner_executor"]),
    "conversational": ("conversational", []),
    "planner": ("task", ["planner_executor"]),
    "critic": ("task", ["reflective"]),
}
_LONG_HORIZONS = ("many_steps", "long_running", "multi_day")
_VARIED_INPUTS = ("mixed_formats", "unstructured")
_OVERSIGHT_FIELDS = ("model", "applies_to", "threshold", "sample_rate", "reviewer_role", "approval_sla")


def _get(facts: Any, path: str, default: Any = None) -> Any:
    cur = facts
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            cur = getattr(cur, part, None)
        if cur is None:
            return default
    return cur


def _cap(capability: Any, key: str) -> Any:
    if capability is None:
        return None
    return capability.get(key) if isinstance(capability, dict) else getattr(capability, key, None)


def default_for(pipeline: str) -> ArchetypeSpec:
    return ArchetypeSpec(primary_type="conversational" if pipeline == "agent" else "task",
                         patterns=["tool_using_react"], source="default",
                         rationale="Default: no profile, guidance or document decided it.")


# --------------------------------------------------------------------------- tier 2: the document
def from_document(facts: Optional[Dict[str, Any]], capability: Any = None) -> Optional[Dict[str, Any]]:
    if not facts:
        return None
    design = _get(facts, "agent_design") or {}
    gov = _get(facts, "governance") or {}
    partial: Dict[str, Any] = {"source": "document", "patterns_add": []}
    subs = [s for s in (design.get("sub_agents") or design.get("agents") or []) if isinstance(s, dict)]
    stage = _cap(capability, "process_stage")
    matched = None
    if stage:
        matched = next((s for s in subs if stage in (s.get("stages") or [])), None)
    if matched is not None:
        primary, extra = _SUB_TYPES.get(str(matched.get("type") or "task"), ("task", []))
        partial["primary_type"] = primary
        partial["patterns_add"] += extra
    elif design.get("primary_type") in TYPES:
        partial["primary_type"] = design["primary_type"]
    partial["patterns_add"] += [p for p in design.get("patterns") or [] if p in PATTERNS]
    if len(subs) > 1 and matched is None:
        partial["patterns_add"].append("multi_agent")
        partial["sub_agents"] = [{"name": s.get("name"), "role": s.get("role") or s.get("type"),
                                  "stages": s.get("stages") or []} for s in subs]
    if design.get("model_preference"):
        partial["model_preference"] = str(design["model_preference"])
    if design.get("max_tool_rounds"):
        partial["max_tool_rounds"] = design["max_tool_rounds"]
    if gov.get("action_authority"):
        partial["action_authority"] = gov["action_authority"]
    if gov.get("reversibility"):
        partial["reversibility"] = gov["reversibility"]
    if isinstance(gov.get("human_oversight"), dict):
        partial["oversight"] = {k: v for k, v in gov["human_oversight"].items() if k in _OVERSIGHT_FIELDS and v}
    criteria = _get(gov, "validation.criteria") or []
    if criteria:
        partial["reflection_criteria"] = [str(c) for c in criteria if c]
    partial["patterns_add"] = list(dict.fromkeys(partial["patterns_add"]))
    meaningful = {k for k in partial if k not in ("source", "patterns_add")} or partial["patterns_add"]
    if not meaningful:
        return None
    partial["rationale"] = "The process document decides it."
    return partial


# --------------------------------------------------------------------------- tier 4: built-in rules
def _requirement(requirements: Any, key: str) -> Any:
    if requirements is None:
        return None
    return requirements.get(key) if isinstance(requirements, dict) else getattr(requirements, key, None)


def from_rules(facts: Optional[Dict[str, Any]], capability: Any = None,
               requirements: Any = None) -> Optional[Dict[str, Any]]:
    ep = _get(facts or {}, "execution_profile") or {}
    partial: Dict[str, Any] = {"source": "rules", "patterns_add": []}
    why: List[str] = []
    mode = ep.get("interaction_mode")
    det = ep.get("workflow_determinism")
    if mode in ("user_dialogue", "embedded_assist"):
        partial["primary_type"] = "conversational"
        why.append(f"interaction mode {mode}")
    elif det == "fixed_steps":
        partial["primary_type"] = "task"
        why.append("fixed steps")
    elif det == "open_ended":
        partial["primary_type"] = "goal"
        partial["patterns_add"].append("planner_executor")
        partial["model_preference"] = "reasoning"
        why.append("open-ended work")
    elif det == "variable_steps":
        partial["primary_type"] = "task"
        why.append("variable steps")
        if ep.get("task_horizon") in _LONG_HORIZONS or ep.get("input_variability") in _VARIED_INPUTS:
            partial["patterns_add"].append("planner_executor")
            why.append("a long horizon or varied input")
    elif capability is None:
        kind = str(_requirement(requirements, "request_type") or _requirement(requirements, "task_type") or "")
        kind = kind.lower()
        if "conversation" in kind or "chat" in kind:
            partial["primary_type"] = "conversational"
            why.append("a conversation request")
        elif "lookup" in kind or "transform" in kind:
            partial["primary_type"] = "task"
            why.append("a simple lookup or transformation")
    integ = _get(facts or {}, "integrations") or {}
    if _cap(capability, "agent_needs_tools") or integ.get("systems") or integ.get("connectors"):
        partial["patterns_add"].append("tool_using_react")
        why.append("it uses tools or systems")
    if "primary_type" not in partial and not partial["patterns_add"]:
        return None
    partial["rationale"] = "Built-in rules: " + ", ".join(why) + "."
    return partial


# --------------------------------------------------------------------------- tiers 3 and 5: guidance
def from_guidance(items: Iterable[Dict[str, Any]], strengths: Iterable[str]) -> Optional[Dict[str, Any]]:
    wanted = set(strengths)
    chosen = [i for i in items or [] if isinstance(i, dict) and i.get("strength") in wanted and i.get("effect")
              and (not i.get("conditions") or i.get("applies") == "true")]
    if not chosen:
        return None
    chosen.sort(key=lambda i: float(i.get("score") or 0))
    partial: Dict[str, Any] = {"source": "guidance", "patterns_add": [], "patterns_remove": [], "oversight": {},
                               "guidance_ids": []}
    for item in chosen:  # lowest score first, so the strongest item wins a field
        effect = item.get("effect") or {}
        for key, value in effect.items():
            if key == "archetype.primary_type":
                partial["primary_type"] = value
            elif key == "archetype.patterns.add":
                partial["patterns_add"] += [p for p in (value if isinstance(value, list) else [value])]
            elif key == "archetype.patterns.remove":
                partial["patterns_remove"] += [p for p in (value if isinstance(value, list) else [value])]
            elif key.startswith("archetype.oversight."):
                partial["oversight"][key.rsplit(".", 1)[1]] = value
            elif key == "archetype.model_preference":
                partial["model_preference"] = value
            elif key == "archetype.max_tool_rounds":
                partial["max_tool_rounds"] = value
        if item.get("id") is not None:
            partial["guidance_ids"].append(item["id"])
    titles = "; ".join(str(i.get("title") or i.get("id")) for i in chosen[-3:])
    partial["rationale"] = f"Guidance: {titles}."
    return partial


# --------------------------------------------------------------------------- composing
def compose(base: ArchetypeSpec, partials: Iterable[Optional[Dict[str, Any]]]) -> ArchetypeSpec:
    spec = copy.deepcopy(base)
    if not isinstance(spec.oversight, OversightSpec):
        spec.oversight = OversightSpec(**(spec.oversight or {}))
    type_source = spec.source
    rationale = [spec.rationale] if spec.rationale else []
    for p in partials:
        if not p:
            continue
        src = p.get("source") or "rules"
        new_type = p.get("primary_type")
        if new_type in TYPES:
            if new_type != spec.primary_type and type_source not in (src, "default") and spec.primary_type != "none":
                spec.conflicts.append(f"{src} chose {new_type} over {type_source}'s {spec.primary_type}.")
            spec.primary_type = new_type
            type_source = src
        for pat in p.get("patterns_add") or []:
            if pat in PATTERNS and pat not in spec.patterns:
                spec.patterns.append(pat)
        for pat in p.get("patterns_remove") or []:
            if pat in spec.patterns:
                spec.patterns.remove(pat)
        for k, v in (p.get("oversight") or {}).items():
            if k in _OVERSIGHT_FIELDS and v not in (None, ""):
                setattr(spec.oversight, k, v)
        for k in ("action_authority", "reversibility", "model_preference", "max_tool_rounds", "confidence"):
            if p.get(k) not in (None, ""):
                setattr(spec, k, p[k])
        if p.get("reflection_criteria"):
            spec.reflection_criteria = list(p["reflection_criteria"])
        if p.get("sub_agents"):
            spec.sub_agents = list(p["sub_agents"])
        for gid in p.get("guidance_ids") or []:
            if gid not in spec.guidance_ids:
                spec.guidance_ids.append(gid)
        if p.get("rationale"):
            rationale = [r for r in rationale if not r.startswith("Default:")] + [str(p["rationale"])]
    spec.source = type_source
    spec.rationale = " ".join(rationale)
    return spec


def enforce_invariants(spec: ArchetypeSpec) -> ArchetypeSpec:
    if spec.action_authority in WRITING_AUTHORITIES or spec.reversibility in COSTLY_REVERSIBILITY:
        if "reflective" not in spec.patterns:
            spec.patterns.append("reflective")
            spec.rationale += " Reflective added: it writes, or its mistakes cost money."
    if spec.primary_type == "goal" and "planner_executor" not in spec.patterns:
        spec.patterns.append("planner_executor")
    if spec.primary_type == "conversational" and "planner_executor" in spec.patterns:
        spec.patterns.remove("planner_executor")
    if spec.max_tool_rounds is not None:
        try:
            spec.max_tool_rounds = max(1, min(20, int(spec.max_tool_rounds)))
        except (TypeError, ValueError):
            spec.max_tool_rounds = None
    if spec.primary_type == "goal" and spec.oversight.model in ("not_applicable", "human_out_of_the_loop"):
        spec.oversight.model = "human_in_the_loop"
        spec.oversight.applies_to = "every_transaction"
        spec.rationale += " Human-in-the-loop required for a goal agent."
    spec.rationale = spec.rationale.strip()
    return spec


def deterministic(facts: Optional[Dict[str, Any]], capability: Any, requirements: Any,
                  guidance_items: Iterable[Dict[str, Any]]) -> Tuple[List[Optional[Dict[str, Any]]], bool]:
    items = list(guidance_items or [])
    partials = [from_guidance(items, ("should", "may")), from_rules(facts, capability, requirements),
                from_guidance(items, ("must", "avoid")), from_document(facts, capability)]
    decided = any(p and p.get("primary_type") in TYPES for p in partials)
    return partials, decided


def resolve(pipeline: str, partials: List[Optional[Dict[str, Any]]],
            model_partial: Optional[Dict[str, Any]] = None) -> ArchetypeSpec:
    return enforce_invariants(compose(default_for(pipeline), [model_partial] + list(partials)))
