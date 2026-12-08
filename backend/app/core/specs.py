"""Typed dataclasses carrying each orchestration decision.

Independent layers fill them facet by facet and then reconcile them safely (agent
design, workflow planning, workflow revision, the code-requirement pipeline). The
Optional/None convention is what makes ``ParallelGroup`` merging safe: never give an
owned field a non-None default. An empty list or dict counts as a decision.
"""
from __future__ import annotations

import copy
import dataclasses
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _merge_optional(target: Any, other: Any) -> None:
    """Copy every field of ``other`` that is not None; ``rationale`` dicts are merged."""
    if other is None:
        return
    for f in dataclasses.fields(other):
        value = getattr(other, f.name)
        if value is None:
            continue
        if f.name == "rationale" and isinstance(value, dict):
            merged = dict(getattr(target, "rationale", None) or {})
            merged.update(value)
            setattr(target, "rationale", merged)
            continue
        setattr(target, f.name, copy.deepcopy(value))


# --------------------------------------------------------------------------- agent side
@dataclass
class RequirementSpec:
    intent: str = ""
    task_type: str = ""
    domain: str = ""
    deliverable: str = ""
    complexity: str = "moderate"
    modality: str = "text"
    needs_tools: bool = False
    needs_connectors: bool = False
    needs_documents: bool = False
    needs_code: bool = False
    needs_web: bool = False
    success_criteria: List[str] = field(default_factory=list)
    constraints: List[str] = field(default_factory=list)
    risk_factors: List[str] = field(default_factory=list)
    unknowns: List[str] = field(default_factory=list)

    def as_prompt_block(self) -> str:
        return json.dumps(dataclasses.asdict(self), indent=2)


V1_CATEGORIES = ["sexual", "hate_and_discrimination", "violence_and_threats", "dangerous_and_criminal_content",
                 "selfharm", "health", "financial", "law", "pii"]
V2_CATEGORIES = ["sexual", "hate_and_discrimination", "violence_and_threats", "dangerous", "criminal", "selfharm",
                 "health", "financial", "law", "pii", "jailbreaking"]


@dataclass
class GuardrailSpec:
    enabled: bool = False
    version: str = "v2"
    action: str = "block"
    thresholds: Dict[str, float] = field(default_factory=dict)
    ignore_other_categories: bool = False
    block_on_error: bool = True
    max_tool_rounds: int = 5
    rationale: str = ""

    def as_request(self) -> Optional[Dict[str, Any]]:
        if not self.enabled:
            return None
        valid = V1_CATEGORIES if self.version == "v1" else V2_CATEGORIES
        thresholds = {}
        for k, v in (self.thresholds or {}).items():
            if k in valid and isinstance(v, (int, float)) and not isinstance(v, bool):
                thresholds[k] = float(v)
        body: Dict[str, Any] = {"action": self.action}
        if self.ignore_other_categories:
            body["ignore_other_categories"] = True
        if thresholds:
            body["custom_category_thresholds"] = thresholds
        key = "moderation_llm_v1" if self.version == "v1" else "moderation_llm_v2"
        return {"block_on_error": bool(self.block_on_error), key: body}

    def describe(self) -> str:
        if not self.enabled:
            return "No guardrails."
        items = sorted((self.thresholds or {}).items(), key=lambda kv: (kv[1] >= 1.0, kv[1], kv[0]))
        parts = [f"{k} {'off' if v >= 1.0 else v}" for k, v in items]
        head = f"Moderation {self.version}, {self.action}"
        return head + (": " + ", ".join(parts) if parts else " (default thresholds)")


@dataclass
class OversightSpec:
    model: str = "not_applicable"  # human_in_the_loop | human_on_the_loop | human_out_of_the_loop | not_applicable
    applies_to: str = "every_transaction"  # every_transaction | exceptions_only | sample | threshold_based
    threshold: Optional[str] = None
    sample_rate: Optional[float] = None
    reviewer_role: Optional[str] = None
    approval_sla: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class ArchetypeSpec:
    primary_type: str = "none"  # task | goal | conversational | none
    patterns: List[str] = field(default_factory=list)
    sub_agents: List[Dict[str, Any]] = field(default_factory=list)
    action_authority: str = "draft"
    reversibility: str = "reversible"
    oversight: OversightSpec = field(default_factory=OversightSpec)
    reflection_criteria: List[str] = field(default_factory=list)
    model_preference: str = "platform_default"
    max_tool_rounds: Optional[int] = None
    source: str = "default"  # document | guidance | rules | llm | default
    confidence: float = 0.0
    rationale: str = ""
    guidance_ids: List[str] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        out = dataclasses.asdict(self)
        out["oversight"] = self.oversight.to_dict() if isinstance(self.oversight, OversightSpec) else self.oversight
        return out


@dataclass
class AgentSpec:
    # identity
    agent_name: Optional[str] = None
    description: Optional[str] = None
    tier: Optional[str] = None
    # capabilities
    tools: Optional[List[Any]] = None
    connectors: Optional[List[Any]] = None
    document_library_ids: Optional[List[str]] = None
    knowledge_graph: Optional[Dict[str, Any]] = None
    requested_library: Optional[Dict[str, Any]] = None
    # model
    model: Optional[str] = None
    temperature: Optional[float] = None
    # safety and rules
    guardrails: Optional[GuardrailSpec] = None
    rules: Optional[List[Any]] = None
    # instructions and creation
    agent_instructions: Optional[str] = None
    agent_id: Optional[str] = None
    archetype: Optional[ArchetypeSpec] = None
    rationale: Optional[Dict[str, str]] = None

    def merge_from(self, other: Optional["AgentSpec"]) -> None:
        _merge_optional(self, other)

    def copy(self) -> "AgentSpec":
        return copy.deepcopy(self)

    def to_config(self) -> Dict[str, Any]:
        from app.config import settings

        return {
            "name": self.agent_name or "Dynamic Agent",
            "description": self.description or "Dynamically created agent",
            "tier": self.tier or "foundation",
            "tools": list(self.tools or []),
            "connectors": list(self.connectors or []),
            "document_library_ids": list(self.document_library_ids or []),
            "knowledge_graph": self.knowledge_graph,
            "requested_library": self.requested_library,
            "model": self.model or settings.DEFAULT_AGENT_MODEL,
            "temperature": self.temperature if self.temperature is not None else 0.5,
            "guardrails": self.guardrails.as_request() if self.guardrails else None,
            "guardrail_spec": self.guardrails,
            "rules": list(self.rules or []),
            "instructions": self.agent_instructions or "",
            "agent_id": self.agent_id,
            "archetype": self.archetype.to_dict() if self.archetype else None,
            "rationale": dict(self.rationale or {}),
        }


# --------------------------------------------------------------------------- workflow side
@dataclass
class CapabilitySpec:
    id: str = ""
    name: str = ""
    purpose: str = ""
    tier: str = "domain"
    inputs: List[str] = field(default_factory=list)
    outputs: List[str] = field(default_factory=list)
    depends_on: List[str] = field(default_factory=list)
    parallelisable: bool = False
    kind: Optional[str] = None  # agent | activity | connector
    mode_rationale: Optional[str] = None
    agent_needs_tools: Optional[bool] = None
    connector_id: Optional[str] = None
    reuse_agent_id: Optional[str] = None
    reuse_reason: Optional[str] = None
    guardrail_fit: Optional[str] = None
    guardrail_gap: Optional[str] = None
    archetype: Optional[Dict[str, Any]] = None
    expanded_from: Optional[str] = None
    spec: Optional[Dict[str, Any]] = None
    process_stage: Optional[str] = None
    process_deviation: Optional[str] = None


@dataclass
class WorkflowSpec:
    goal: str = ""
    workflow_name: Optional[str] = None
    description: Optional[str] = None
    inventory: Optional[Dict[str, Any]] = None
    capabilities: Optional[List[CapabilitySpec]] = None
    data_contract: Optional[Dict[str, Any]] = None
    provisioned_agents: Optional[Dict[str, Any]] = None
    topology: Optional[Dict[str, Any]] = None
    dag: Optional[Dict[str, Any]] = None
    guardrails: Optional[Dict[str, Any]] = None
    definition: Optional[Dict[str, Any]] = None
    registry_workflow_id: Optional[str] = None
    rationale: Optional[Dict[str, str]] = None


@dataclass
class WorkflowRevisionSpec:
    workflow_name: str = ""
    instruction: str = ""
    focus_step_ids: List[str] = field(default_factory=list)
    origin: str = "editor"  # editor | planner
    execution_id: Optional[str] = None
    base: Optional[Dict[str, Any]] = None
    base_hash: Optional[str] = None
    catalog: Optional[Dict[str, Any]] = None
    base_issues: Optional[List[Any]] = None
    history: Optional[List[Any]] = None
    diagnosis: Optional[Dict[str, Any]] = None
    operations: Optional[List[Dict[str, Any]]] = None
    code_fixes: Optional[List[Dict[str, Any]]] = None
    plan: Optional[Dict[str, Any]] = None
    operations_given: bool = False
    summary: Optional[str] = None
    clarification: Optional[str] = None
    reasoning: Optional[str] = None
    proposed: Optional[Dict[str, Any]] = None
    outcomes: Optional[List[Dict[str, Any]]] = None
    notes: List[str] = field(default_factory=list)
    validation: Optional[Dict[str, Any]] = None
    diff: Optional[Dict[str, Any]] = None
    revision_id: Optional[str] = None
    status: str = "proposed"


# --------------------------------------------------------------------------- code side
@dataclass
class CodeNeed:
    purpose: str = "tool"  # tool | activity
    origin: str = "chat"  # chat | workflow | explicit | runtime | feedback
    intent: str = ""
    name_hint: Optional[str] = None
    goal: Optional[str] = None
    capability: Optional[Dict[str, Any]] = None
    contract: Optional[Dict[str, Any]] = None
    upstream: List[Dict[str, Any]] = field(default_factory=list)
    downstream: List[Dict[str, Any]] = field(default_factory=list)
    guidance: Optional[str] = None
    draft: Optional[Dict[str, Any]] = None
    requirement: Optional["CodeRequirement"] = None
    industry_knowledge: List[Dict[str, Any]] = field(default_factory=list)


_PURE_API = "No external API. This is a pure computation using the standard library."


@dataclass
class CodeRequirement:
    """The Tool Service's SynthesisSpec v2 contract."""

    name: str = ""
    description: str = ""
    purpose: str = "tool"
    kind: str = "pure"
    input_schema: Dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}, "required": []})
    output_schema: Optional[Dict[str, Any]] = None
    examples: List[Dict[str, Any]] = field(default_factory=list)
    api_details: str = _PURE_API
    secrets: List[str] = field(default_factory=list)
    side_effects: str = "none"
    http_fixtures: List[Dict[str, Any]] = field(default_factory=list)
    origin: str = "chat"
    feedback: List[str] = field(default_factory=list)
    checks: List[Dict[str, Any]] = field(default_factory=list)
    regression_inputs: List[Dict[str, Any]] = field(default_factory=list)
    industry_knowledge: List[Dict[str, Any]] = field(default_factory=list)
    industry_refs: List[str] = field(default_factory=list)

    def as_request(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "name": self.name, "description": self.description, "purpose": self.purpose, "kind": self.kind,
            "input_schema": copy.deepcopy(self.input_schema), "output_schema": copy.deepcopy(self.output_schema),
            "examples": copy.deepcopy(self.examples), "api_details": self.api_details, "secrets": list(self.secrets),
            "side_effects": self.side_effects, "http_fixtures": copy.deepcopy(self.http_fixtures),
            "origin": self.origin,
        }
        for key in ("feedback", "checks", "regression_inputs", "industry_knowledge"):
            value = getattr(self, key)
            if value:
                out[key] = copy.deepcopy(value)
        return out

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "CodeRequirement":
        names = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: copy.deepcopy(v) for k, v in (data or {}).items() if k in names})


@dataclass
class CodeResolution:
    status: str = "failed"  # reused | built | pending_approval | blocked | failed
    name: Optional[str] = None
    version: Optional[int] = None
    tool_id: Optional[str] = None
    purpose: str = "tool"
    reason: Optional[str] = None
    message: Optional[str] = None
    issues: List[str] = field(default_factory=list)
    requirement: Optional[CodeRequirement] = None
    output_schema: Optional[Dict[str, Any]] = None
    review_required: bool = False
    retry_requirement: Optional[CodeRequirement] = None
    rolled_back: bool = False
    created: bool = False

    @property
    def usable(self) -> bool:
        return self.status in ("reused", "built")

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status, "tool_name": self.name, "version": self.version, "tool_id": self.tool_id,
            "purpose": self.purpose, "reason": self.reason, "message": self.message, "issues": list(self.issues),
            "requirement": self.requirement.as_request() if self.requirement else None,
            "output_schema": self.output_schema, "review_required": self.review_required,
            "rolled_back": self.rolled_back, "created": self.created, "usable": self.usable,
        }
