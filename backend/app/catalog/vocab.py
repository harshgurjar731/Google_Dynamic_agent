"""Closed vocabularies that application code branches on.

Schemes, subject types, predicates, link predicates, agent tiers, data classes,
capabilities, agent types and patterns, and the oversight and governance enums. Also
renders the tier rules prompt block. Editing ``_TIER_META`` changes what the model is
told. ``domain.system`` is a root sibling of the industries: a classification node for
foundation-tier agents, not a knowledge domain.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional


class _StrEnum(str, Enum):
    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return str(self.value)


class Scheme(_StrEnum):
    AGENT_TIER = "agent_tier"
    DOMAIN = "domain"
    CAPABILITY = "capability"
    DATA_CLASS = "data_class"
    PROCESS = "process"
    AGENT_TYPE = "agent_type"
    AGENT_PATTERN = "agent_pattern"


class SubjectType(_StrEnum):
    AGENT = "agent"
    TOOL = "tool"
    CONNECTOR = "connector"
    WORKFLOW = "workflow"
    LIBRARY = "library"


class Predicate(_StrEnum):
    HAS_TIER = "has_tier"
    HAS_AGENT_TYPE = "has_agent_type"
    HAS_PATTERN = "has_pattern"
    SERVES_DOMAIN = "serves_domain"
    HANDLES_DATA_CLASS = "handles_data_class"
    REQUIRES_CAPABILITY = "requires_capability"
    PROVIDES_CAPABILITY = "provides_capability"
    EGRESSES_TO = "egresses_to"
    IMPLEMENTS_PROCESS = "implements_process"


class ConceptLinkPredicate(_StrEnum):
    PART_OF_DOMAIN = "part_of_domain"


# --------------------------------------------------------------------------- tiers
class AgentTier(_StrEnum):
    FOUNDATION = "foundation"
    DOMAIN = "domain"
    USE_CASE = "use_case"


AGENT_TIERS = tuple(t.value for t in AgentTier)
DEFAULT_TIER = AgentTier.DOMAIN
SYSTEM_DOMAIN = "domain.system"


def domains_for_tier(tier: Any) -> Optional[List[str]]:
    """A foundation agent's domain is fixed by its tier; other tiers have no fixed domain."""
    return [SYSTEM_DOMAIN] if coerce_tier(tier) == AgentTier.FOUNDATION.value else None


# --------------------------------------------------------------------------- data classes
class DataClass(_StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    FINANCIAL = "financial"
    PII = "pii"


RESTRICTED_DATA_CLASSES = frozenset({DataClass.PII.value, DataClass.FINANCIAL.value})


# --------------------------------------------------------------------------- capabilities
class Capability(_StrEnum):
    REASONING = "capability.reasoning"
    REASONING_ASSESSMENT = "capability.reasoning.assessment"
    REASONING_EXTRACTION = "capability.reasoning.extraction"
    REASONING_SUMMARISATION = "capability.reasoning.summarisation"
    GOVERNANCE = "capability.governance"
    RETRIEVAL = "capability.retrieval"
    INTEGRATION = "capability.integration"
    INTEGRATION_READ = "capability.integration.read"
    INTEGRATION_WRITE = "capability.integration.write"
    COMPUTATION = "capability.computation"


CAPABILITIES = tuple(c.value for c in Capability)


def capability_covers(required: str, provided: str) -> bool:
    """A provided capability covers a requirement at or below it (a prefix test)."""
    if not required or not provided:
        return False
    return required == provided or required.startswith(provided + ".")


CLOSED_SCHEMES = frozenset({Scheme.AGENT_TIER.value, Scheme.CAPABILITY.value, Scheme.DATA_CLASS.value,
                            Scheme.AGENT_TYPE.value, Scheme.AGENT_PATTERN.value})


# --------------------------------------------------------------------------- agent shapes
class AgentType(_StrEnum):
    TASK = "task"
    GOAL = "goal"
    CONVERSATIONAL = "conversational"
    NONE = "none"


class AgentPattern(_StrEnum):
    TOOL_USING_REACT = "tool_using_react"
    PLANNER_EXECUTOR = "planner_executor"
    REFLECTIVE = "reflective"
    MULTI_AGENT = "multi_agent"


AGENT_TYPES = tuple(t.value for t in AgentType)
AGENT_PATTERNS = tuple(p.value for p in AgentPattern)


def agent_type_concept(value: Any) -> str:
    return f"agent_type.{getattr(value, 'value', value)}"


def agent_pattern_concept(value: Any) -> str:
    return f"agent_pattern.{getattr(value, 'value', value)}"


# --------------------------------------------------------------------------- governance
class OversightModel(_StrEnum):
    HUMAN_IN_THE_LOOP = "human_in_the_loop"
    HUMAN_ON_THE_LOOP = "human_on_the_loop"
    HUMAN_OUT_OF_THE_LOOP = "human_out_of_the_loop"
    NOT_APPLICABLE = "not_applicable"


OVERSIGHT_APPLIES_TO = ("every_transaction", "exceptions_only", "sample", "threshold_based")
ACTION_AUTHORITIES = ("read_only", "draft", "recommend", "write", "transact")
REVERSIBILITY = ("reversible", "correctable", "financial_impact", "irreversible")
WRITING_AUTHORITIES = frozenset({"write", "transact"})
COSTLY_REVERSIBILITY = frozenset({"financial_impact", "irreversible"})

TREE_LEVELS = ("industry", "domain", "subdomain", "process", "subprocess")


# --------------------------------------------------------------------------- tier meta (reaches prompts)
_TIER_META: Dict[str, Dict[str, str]] = {
    AgentTier.FOUNDATION.value: {
        "label": "Foundation",
        "description": "Cross-cutting agents every workflow can use: guardrails, moderation, safety screens, "
                       "formatting and final-response generation.",
        "reuse": "Always reuse an existing foundation agent that does the job; never create a second one with the "
                 "same purpose.",
        "naming": "Name it after the function alone, prefixed foundation_ (for example foundation_pii_screen); "
                  "never put a domain, product or customer in the name.",
        "domain": "Its domain is always System (domain.system). It must not mention or depend on any business "
                  "domain.",
    },
    AgentTier.DOMAIN.value: {
        "label": "Domain",
        "description": "Specialists that know one domain's vocabulary, rules and data and are reused by every "
                       "workflow in that domain.",
        "reuse": "Reuse an existing agent of the same domain whose purpose matches; create one only when none "
                 "covers the capability.",
        "naming": "Name it <domain>_<function> (for example mortgage_affordability_assessor).",
        "domain": "File it under the most specific domain it serves (a subdomain where one fits).",
    },
    AgentTier.USE_CASE.value: {
        "label": "Use case",
        "description": "Agents built for one workflow's specific step, with inputs and outputs shaped to that "
                       "workflow.",
        "reuse": "Reuse only when the use case is the same; otherwise create a new one.",
        "naming": "Name it after the workflow and the step (for example remortgage_offer_letter_writer).",
        "domain": "File it under the workflow's domain.",
    },
}


def tier_labels() -> List[Dict[str, str]]:
    return [{"value": t, "label": _TIER_META[t]["label"], "description": _TIER_META[t]["description"]}
            for t in AGENT_TIERS]


def tier_rules_block() -> str:
    lines = ["## Agent tier classification — every agent belongs to exactly one tier", ""]
    for t in AGENT_TIERS:
        meta = _TIER_META[t]
        lines += [f"### {meta['label']} (`{t}`)", meta["description"],
                  f"- Reuse: {meta['reuse']}", f"- Naming: {meta['naming']}", f"- Domain: {meta['domain']}", ""]
    lines += ["### Before creating an agent",
              "1. Decide its tier from what it does, not from where it is first used.",
              "2. Look for an existing agent of that tier that already does the job, and reuse it if one does.",
              "3. Name it by the tier's naming rule and file it under the tier's domain rule.",
              "4. A cross-cutting check (guardrail, moderation, PII, formatting) is always foundation."]
    return "\n".join(lines)


def coerce_tier(value: Any) -> str:
    v = str(getattr(value, "value", value) or "").strip().lower().replace("-", "_").replace(" ", "_")
    if v.startswith("agent_tier."):
        v = v.split(".", 1)[1]
    if v in ("usecase", "use"):
        v = "use_case"
    return v if v in AGENT_TIERS else DEFAULT_TIER.value
