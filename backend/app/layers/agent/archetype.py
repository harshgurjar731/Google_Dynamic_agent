"""Shared archetype helpers: per-type and per-pattern design instructions, applying a
decided archetype's model and tool-round budget, and tagging agents by type in the
catalog.

Google Cloud build: the model preference ``reasoning`` maps to ``AGENT_MODEL_REASONING``;
``large``/``medium``/``small`` map to ``AGENT_MODEL_LARGE/MEDIUM/SMALL``.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

TYPE_INSTRUCTIONS = {
    "task": ("A TASK agent: it receives one well-defined unit of work, completes it in a bounded number of steps and "
             "returns a structured result. It does not chat, ask open questions or wander beyond the task; when the "
             "input is insufficient it says exactly what is missing and returns what it could determine."),
    "conversational": ("A CONVERSATIONAL agent: it talks with a person over several turns, keeps track of what has "
                       "been said, asks one clear question at a time when it needs information, and confirms before "
                       "acting on the person's behalf. It keeps answers short and grounded in its tools and sources."),
    "goal": ("A GOAL agent: it is given an outcome, not a procedure. It plans the steps, executes them, checks "
             "progress against the goal after each step and re-plans when a step fails or reveals something new. It "
             "stops when the goal is met, when it cannot be met, or when its step budget runs out, and reports which."),
}

PATTERN_INSTRUCTIONS = {
    "tool_using_react": ("Reason, then act with a tool, then observe the result before the next step. Never state a "
                         "fact a tool could verify without calling it; never invent a tool result."),
    "planner_executor": ("Write a short numbered plan before acting, execute it step by step, and revise the plan "
                         "explicitly when a step's result changes what is needed."),
    "reflective": ("Before returning, check the draft output against the validation criteria and the input; fix what "
                   "fails and say what was checked. Never return an output that failed a check without saying so."),
    "multi_agent": ("Split the work between the specialised sub-agents named below, hand each only what it needs, "
                    "and reconcile their results; the final answer is yours to verify."),
}


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def describe(archetype: Any) -> str:
    primary = _get(archetype, "primary_type")
    if archetype is None or not primary or primary == "none":
        return ""
    lines = ["## Agent type", TYPE_INSTRUCTIONS.get(primary, "")]
    for p in _get(archetype, "patterns") or []:
        text = PATTERN_INSTRUCTIONS.get(p)
        if text:
            lines.append(f"- {text}")
    criteria = [str(c) for c in _get(archetype, "reflection_criteria") or [] if c]
    if criteria:
        lines.append("Validation criteria the output is checked against: " + "; ".join(criteria))
    oversight = _get(archetype, "oversight")
    if _get(oversight, "model") == "human_in_the_loop":
        applies = _get(oversight, "applies_to")
        threshold = _get(oversight, "threshold")
        if applies == "exceptions_only":
            lines.append("Return JSON that includes a boolean field `needs_review`: true when the case is an "
                         "exception a person must look at, false otherwise.")
        elif applies == "threshold_based" and threshold:
            lines.append(f"Return JSON that includes the field named in this review threshold: {threshold}.")
    lines.append("Write these behaviours into agent_instructions.")
    return "\n".join(line for line in lines if line)


def design_block(capability: Any) -> str:
    text = describe(_get(capability, "archetype"))
    return "\n\n" + text if text else ""


def model_for(archetype: Any, current: Optional[str]) -> Optional[str]:
    from app.config import resolve_agent_model, settings

    pref = _get(archetype, "model_preference") or "platform_default"
    wanted = {"reasoning": settings.AGENT_MODEL_REASONING, "large": settings.AGENT_MODEL_LARGE,
              "medium": settings.AGENT_MODEL_MEDIUM, "small": settings.AGENT_MODEL_SMALL}.get(pref)
    if not wanted:
        return current
    resolved = resolve_agent_model(wanted)
    if resolved == settings.DEFAULT_AGENT_MODEL and wanted != settings.DEFAULT_AGENT_MODEL:
        return current or resolved  # never silently downgrade
    return resolved


def tool_rounds(archetype: Any, current: int) -> int:
    limit = _get(archetype, "max_tool_rounds")
    try:
        return min(int(current), int(limit)) if limit else int(current)
    except (TypeError, ValueError):
        return int(current)


def tag(subject_type: str, subject_id: Optional[str], archetype: Any) -> None:
    if not subject_id or archetype is None:
        return
    try:
        from app.catalog import store, vocab

        primary = _get(archetype, "primary_type")
        if primary and primary != "none":
            store.set_annotations(subject_type, subject_id, vocab.Predicate.HAS_AGENT_TYPE.value,
                                  [vocab.agent_type_concept(primary)], source="pipeline")
        patterns = [vocab.agent_pattern_concept(p) for p in _get(archetype, "patterns") or []]
        if patterns:
            store.set_annotations(subject_type, subject_id, vocab.Predicate.HAS_PATTERN.value, patterns,
                                  source="pipeline")
    except Exception as exc:  # noqa: BLE001 - tagging never breaks a build
        logger.debug("archetype tag skipped for %s %s: %s", subject_type, subject_id, exc)


def compatible(agent_id: str, archetype: Any) -> bool:
    primary = _get(archetype, "primary_type")
    if not primary or primary == "none":
        return True
    try:
        from app.catalog import store, vocab

        tags = store.annotations_for("agent", agent_id).get(vocab.Predicate.HAS_AGENT_TYPE.value) or []
    except Exception:  # noqa: BLE001
        return True
    if not tags:
        return True
    ids = {t.get("id") if isinstance(t, dict) else str(t) for t in tags}
    return vocab.agent_type_concept(primary) in ids
