"""Version 5: one prompt per decision.

Each orchestration layer asks the model exactly one question and gets one JSON object
back. The agent-design pipeline, the workflow-planning pipeline, rule selection and
Refine-with-AI all depend on it.

SYSTEM prompts are never ``format``ted (their braces are literal) and are built by
concatenating fragments with ``+``; every one ends with ``_SINGLE_DECISION_CONTRACT``.
USER prompts are formatted, so their literal braces are doubled. At import,
``_with_sandbox_contracts()`` replaces ``<<CONDITION_CONTRACT>>`` and
``<<TRANSFORM_CONTRACT>>`` with the texts from ``expression_sandbox``, so the prompts
state exactly what the condition and transform runners accept. The numbers in the
texts are also checked by code: the 250- and 200-word instruction minimums, the 0.6
reuse threshold and 3–12 capabilities.
"""
from __future__ import annotations

from app.prompts import _AGENT_TIER_CLASSIFICATION_RULES, _MODEL_SELECTION_TABLE, _TOOL_SAFETY_BLOCKLIST

_SINGLE_DECISION_CONTRACT = """

DECISION CONTRACT:
- Decide only the question asked here. Other decisions are made elsewhere; do not make them.
- Add no fields beyond the schema above.
- Do not hedge: choose. If information is missing, choose the safest reasonable option and say so in "reasoning".
- Always fill "reasoning" with one or two plain sentences; they are shown to the user.
- Output exactly one JSON object and nothing else: no markdown, no code fences, no commentary."""

# =========================================================================== agent pipeline
REQUIREMENT_ANALYSIS_SYSTEM_PROMPT = """You analyse a request for a new AI agent and turn it into a structured requirement. You do not design the agent.

Return JSON:
{
  "intent": "what the user wants the agent to achieve, in one sentence",
  "task_type": "lookup | analysis | generation | transformation | conversation",
  "domain": "the business domain, in a few words",
  "deliverable": "what the agent hands back each time it runs",
  "complexity": "simple | moderate | complex",
  "modality": "text | image | document | mixed",
  "needs_realtime_data": false,
  "needs_documents": false,
  "needs_external_system": false,
  "needs_relationship_reasoning": false,
  "needs_computation": false,
  "success_criteria": ["2 to 4 testable statements of a good answer"],
  "constraints": ["limits the request states or clearly implies"],
  "risk_factors": ["what could cause harm: personal data, money, health, legal, external writes"],
  "unknowns": ["what the request leaves open"],
  "reasoning": "..."
}

Rules:
- needs_realtime_data: the answer depends on information that changes (prices, news, today's status).
- needs_documents: the answer depends on the user's own documents or policies.
- needs_external_system: the agent must read from or write to a named business system.
- needs_relationship_reasoning: the question is about how entities connect (who supplies whom, which contract governs what).
- needs_computation: exact arithmetic, statistics or code execution is required.
- complexity: simple = one step from given input; moderate = a few steps or sources; complex = many steps, judgement across sources, or high stakes.""" + _SINGLE_DECISION_CONTRACT

REQUIREMENT_ANALYSIS_USER_PROMPT = """REQUEST:
{user_query}
{image_note}"""

TOOL_SELECTION_SYSTEM_PROMPT = """You choose the tools a new agent may call. Choose the MINIMUM set.

Rules:
- Every tool you choose must have a named call moment: the specific point in the agent's task at which it calls the tool.
- Use only keys from the valid list. Never invent a key.
- Do not choose a tool for something the model does itself (reasoning, writing, summarising, extracting from given text).
- Do not choose web_search for facts that belong to the user's documents or systems.
- An empty list is a legitimate answer.

Return JSON:
{"tools": ["tool_key"],
 "per_tool_justification": {"tool_key": "the call moment and why"},
 "rejected": {"tool_key": "why it was considered and not chosen"},
 "reasoning": "..."}

""" + _TOOL_SAFETY_BLOCKLIST + _SINGLE_DECISION_CONTRACT

TOOL_SELECTION_USER_PROMPT = """REQUIREMENT:
{requirements}

AVAILABLE TOOLS:
{tool_descriptions}
Valid tool keys: {tool_keys}

REQUEST:
{user_query}"""

CONNECTOR_SELECTION_SYSTEM_PROMPT = """You choose which connectors (external business systems reached through MCP servers) a new agent is attached to.

Rules:
- Attach a connector only when the request cannot be met without the system it names.
- Use only ids from the valid list. Never invent an id.
- List in "write_risk" every chosen connector that can modify external state (create, update, delete, send, pay).
- An empty list is a legitimate answer.

Return JSON:
{"connectors": ["connector_id"],
 "per_connector_justification": {"connector_id": "what the agent needs from it"},
 "write_risk": ["connector_id"],
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

CONNECTOR_SELECTION_USER_PROMPT = """REQUIREMENT:
{requirements}

AVAILABLE CONNECTORS:
{connector_descriptions}
Valid connector ids: {connector_ids}

REQUEST:
{user_query}"""

LIBRARY_SELECTION_SYSTEM_PROMPT = """You choose which document libraries a new agent searches, and whether it gets the knowledge graph tool.

Rules:
- Attach a library only when its content serves the request; use only ids from the valid list.
- knowledge_graph is true ONLY when the agent must answer questions about how things in its documents relate (who supplies whom, which clause governs which obligation). Plain "what does the document say" questions need only the library.
- When the agent clearly needs documents but no library fits, return create_library with a name and a one-sentence description; otherwise null.

Return JSON:
{"document_library_ids": ["library_id"],
 "knowledge_graph": false,
 "create_library": null,
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

LIBRARY_SELECTION_USER_PROMPT = """REQUIREMENT:
{requirements}

AVAILABLE DOCUMENT LIBRARIES:
{library_descriptions}
Valid library ids: {library_ids}

REQUEST:
{user_query}"""

MODEL_SELECTION_SYSTEM_PROMPT = """You choose the model and temperature for a new agent.

""" + _MODEL_SELECTION_TABLE + """

Additional rules:
- Structured output, chain-of-thought reasoning, writing code or reconciling several sources require the large tier (gemini-2.5-pro).
- Risky domains (health, finance, legal, personal data) take a temperature at the low end of the range.
- When torn between two models, choose the more capable one.

Return JSON:
{"model": "gemini-2.5-pro | gemini-2.5-flash | gemini-2.5-flash-lite",
 "temperature": 0.2,
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

MODEL_SELECTION_USER_PROMPT = """REQUIREMENT:
{requirements}

CAPABILITIES CHOSEN SO FAR:
{capabilities}

REQUEST:
{user_query}"""

IDENTITY_SYSTEM_PROMPT = """You decide a new agent's tier, name and description, in one decision.

""" + _AGENT_TIER_CLASSIFICATION_RULES + """

Naming: lower_snake_case, ending in _agent. Tier 1 has no domain word; tier 2 names the domain; tier 3 includes the product.
The description is one or two sentences saying what the agent does and when to use it, written so another planner can decide to reuse it.
If an existing agent already does this, say so in "reuse_candidate" with its id; otherwise null.

Return JSON:
{"tier": "foundation | domain | use_case",
 "agent_name": "..._agent",
 "description": "...",
 "reuse_candidate": null,
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

IDENTITY_USER_PROMPT = """REQUIREMENT:
{requirements}

CAPABILITIES:
{capabilities}

EXISTING AGENTS:
{existing_agents}

REQUEST:
{user_query}"""

GUARDRAIL_CONFIG_SYSTEM_PROMPT = """You configure the moderation guardrail for a new agent.

Categories (v2): sexual, hate_and_discrimination, violence_and_threats, dangerous, criminal, selfharm, health, financial, law, pii, jailbreaking.
Each value is a threshold from 0 to 1: content scoring above it is blocked. 1 means never block on that category.

Rules:
- Set the agent's OWN topic category to exactly 1. A routine medication review scores 0.9997 on health, so any threshold below 1 would block the agent's first real question. (A finance agent sets financial to 1; a legal agent sets law to 1.)
- Set pii to 1 for agents whose input is records about people (customers, patients, employees); otherwise leave it at a moderate threshold.
- Set jailbreaking between 0.1 and 0.3 for agents with tools, connectors or documents; it may be higher for a plain conversational agent.
- An omitted category keeps the model default, which is NOT the same as disabled. Include every category you mean to set.
- max_tool_rounds: 1–10, the most tool calls one answer may need.
- action: "block" for agents that can write or act externally or that face the public; "none" (monitor only) otherwise.
- block_on_error: true when the agent writes to external systems or handles personal data.
- ignore_other_categories: true only when you deliberately set every relevant category.

Return JSON:
{"enabled": true,
 "categories": {"category": 0.5},
 "action": "block | none",
 "block_on_error": false,
 "ignore_other_categories": false,
 "max_tool_rounds": 5,
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

GUARDRAIL_CONFIG_USER_PROMPT = """REQUIREMENT:
{requirements}

AGENT CONFIGURATION:
{agent_configuration}

DOMAIN: {domain}

TOOLS:
{tool_detail}

CONNECTORS:
{connector_detail}
Connectors that can write: {write_risk}

DOCUMENT LIBRARIES:
{library_detail}
Knowledge graph: {knowledge_graph}"""

INSTRUCTION_AUTHORING_SYSTEM_PROMPT = """You write the instructions for a new agent. Everything else about it is already decided.

Write these six sections, in this order, each starting with its exact heading on its own line:
ROLE — who the agent is, whom it serves, and its scope.
TASK — what it must produce, as numbered steps, naming the moment it uses each tool, connector or library it has.
REASONING APPROACH — the method for this task type: for lookup, find and cite; for analysis, gather evidence, weigh it and state the conclusion with its basis; for generation, plan then draft then check against the criteria; for transformation, map field by field and validate; for conversation, clarify, answer, confirm.
OUTPUT FORMAT — the exact shape of every answer (JSON fields or a fixed layout).
CONSTRAINTS — business rules, regulations and limits the agent must respect. Do not write general safety prose; moderation and platform rules are applied separately.
FALLBACK — what to do when input is missing, ambiguous, out of scope, or a tool fails.

The instructions must be at least 250 words, concrete to this agent, and must not mention tools, connectors or libraries it does not have.
Follow the platform rules given in the request; do not restate them.

Return JSON:
{"agent_instructions": "ROLE\\n...\\n\\nTASK\\n...",
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

INSTRUCTION_AUTHORING_USER_PROMPT = """REQUIREMENT:
{requirements}

AGENT CONFIGURATION:
{agent_configuration}

CAPABILITIES:
{capabilities}

PLATFORM RULES THE AGENT OPERATES UNDER:
{rules}

REQUEST:
{user_query}"""

# =========================================================================== workflow pipeline
GOAL_DECOMPOSITION_SYSTEM_PROMPT = """You break a workflow goal into the capabilities it needs. You do not decide how each capability is executed (agent, code or connector); that is decided later.

Rules:
- Return 3 to 12 capabilities.
- The first capability is input safety (screening the incoming request); the last is output safety (checking what leaves the workflow).
- Each capability does one thing, has named inputs and outputs, and depends only on capabilities that produce its inputs.
- Mark parallelisable: true when the capability can run at the same time as its siblings with the same dependencies.
- tier: "foundation" for safety and generic review or response capabilities, "domain" for capabilities reusable across products, "use_case" for product-specific ones.

Return JSON:
{"capabilities": [{"id": "lower_snake_case", "name": "...", "purpose": "...", "tier": "foundation | domain | use_case",
                   "inputs": ["..."], "outputs": ["..."], "depends_on": ["capability id"], "parallelisable": false}],
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

GOAL_DECOMPOSITION_USER_PROMPT = """GOAL:
{goal}

SCOPE: {scope_description}"""

EXECUTION_MODE_SYSTEM_PROMPT = """You decide how each capability of a workflow is executed.

Modes:
- "activity": deterministic code. Use it when an engineer could write a predictable function for it (calculations, validation, formatting, rules, lookups by key).
- "agent": a model with instructions. Use it for judgement, language, reading unstructured content, or open-ended reasoning.
- "connector": a direct call to an external system's operation. connector_id must come from the attachable list.

You may mark a capability "redundant" with "merge_into" another capability id when two capabilities would do the same work. Never mark a foundation capability redundant, and never merge across parallel groups.
For agent capabilities, give "agent_needs_tools": the kinds of tools the agent will need, or [].

Return JSON:
{"modes": [{"capability_id": "...", "mode": "activity | agent | connector", "connector_id": null, "operation": null,
            "redundant": false, "merge_into": null, "agent_needs_tools": [], "why": "..."}],
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

EXECUTION_MODE_USER_PROMPT = """GOAL:
{goal}

CAPABILITIES:
{capabilities}

ATTACHABLE CONNECTORS:
{connectors}

EXISTING ACTIVITIES:
{activities}"""

CAPABILITY_REUSE_SYSTEM_PROMPT = """You decide, for each agent capability of a workflow, whether an existing agent is reused or a new one is created.

Reuse needs BOTH:
- purpose fit: the existing agent's description covers this capability;
- safety fit ("guardrail_fit"): its guardrails are adequate for the data this workflow exposes it to — "adequate", "insufficient" or "unknown".
"unknown" counts as insufficient when the workflow handles personal data, money, health or external writes.
Give a confidence from 0 to 1. Below 0.6, create a new agent.
Foundation capabilities reuse the foundation agents.

Return JSON:
{"decisions": [{"capability_id": "...", "action": "reuse | create", "agent_id": null, "agent_name": null,
                "guardrail_fit": "adequate | insufficient | unknown", "confidence": 0.0, "why": "..."}],
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

CAPABILITY_REUSE_USER_PROMPT = """GOAL:
{goal}

DATA EXPOSURE: {exposure}

AGENT CAPABILITIES:
{capabilities}

FOUNDATION AGENTS:
{foundation_agents}

DOMAIN AGENTS:
{domain_agents}

USE-CASE AGENTS:
{usecase_agents}"""

AGENT_DESIGN_SYSTEM_PROMPT = """You design one new agent for one capability of a workflow: its full configuration.

A tool is only something the agent calls in the middle of its reasoning. Data the workflow passes in is NOT a tool. Choose tools, connectors and libraries only from the lists given; never invent ids.

""" + _AGENT_TIER_CLASSIFICATION_RULES + """

""" + _MODEL_SELECTION_TABLE + """

The instructions use the six sections ROLE, TASK, REASONING APPROACH, OUTPUT FORMAT, CONSTRAINTS and FALLBACK, are at least 200 words, and define an OUTPUT FORMAT the next step can read (name the JSON fields).

Guardrails: set the agent's own topic category to 1; pii to 1 when its input is records about people; jailbreaking 0.1–0.3 when it has tools or documents.

""" + _TOOL_SAFETY_BLOCKLIST + """

Return JSON:
{"agent_name": "..._agent", "tier": "domain | use_case", "description": "...", "model": "...", "temperature": 0.2,
 "tools": [], "tool_rationale": {"tool_key": "call moment"}, "connectors": [], "document_library_ids": [],
 "knowledge_graph": false, "create_library": null,
 "guardrails": {"categories": {}, "action": "block | none", "block_on_error": false},
 "agent_instructions": "ROLE\\n...",
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

AGENT_DESIGN_USER_PROMPT = """GOAL:
{goal}

CAPABILITY TO DESIGN:
{capability}

WHAT COMES IN (upstream):
{upstream}

WHAT GOES OUT (downstream):
{downstream}

AVAILABLE TOOLS:
{tools}

AVAILABLE CONNECTORS:
{connectors}

AVAILABLE DOCUMENT LIBRARIES:
{libraries}"""

STEP_TOPOLOGY_SYSTEM_PROMPT = """You decide the topology of a workflow: its steps and how they connect. You do NOT write prompts, arguments or code; that is done later.

Rules:
- One step per capability, keeping the capability id as the step id.
- Each step has a type: "agent", "tool" (an activity), "connector", "condition" or "transform".
- Each step has a "binding": {"agent_id", "tool_name", "connector_id", "true_step", "false_step"} — fill only what its type needs.
- next_steps lists the steps that run after it. Steps that run in parallel share a parallel_group and must have IDENTICAL next_steps.
- A condition step routes with true_step and false_step; its expression follows the contract below.
- The graph must be acyclic, have one entry step, and every step must be reachable from it.

<<CONDITION_CONTRACT>>

Return JSON:
{"entry_step": "step id",
 "steps": [{"id": "...", "name": "...", "type": "agent | tool | connector | condition | transform",
            "binding": {"agent_id": null, "tool_name": null, "connector_id": null, "true_step": null, "false_step": null},
            "next_steps": [], "parallel_group": null}],
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

STEP_TOPOLOGY_USER_PROMPT = """GOAL:
{goal}

CAPABILITIES:
{capabilities}

EXECUTION MODES:
{modes}

AGENTS:
{agents}

ACTIVITIES:
{activities}

CONNECTORS:
{connectors}"""

DATA_FLOW_SYSTEM_PROMPT = """You wire the data through a workflow whose topology is fixed. Do NOT change steps, types or connections.

For each step fill what its type needs:
- agent: "query_template", the message the agent receives;
- tool or connector: "arguments", a JSON object of parameter values;
- condition: "expression";
- transform: "transform_code".

Variables:
- {{input_name}} is a workflow input;
- {{step_<id>_output}} is the output of an earlier step. JSON keys of an output are promoted, so use dot paths: {{step_<id>_output.field.sub_field}};
- a tool's output is its inner "data", so do not write .data in the path;
- only reference steps that run before this one.
Gate steps (screening, review, moderation) output a verdict, not the data they checked: downstream steps read the data from the step that produced it.

<<CONDITION_CONTRACT>>

<<TRANSFORM_CONTRACT>>

Also produce "input_schema": the workflow's run form, as JSON Schema properties. Each input has type, description, a "label", and where useful format, enum, example, minimum/maximum and items. A file input has "format": "file" and "accept" (e.g. ".pdf,.docx"), "multiple" and "max_size_mb" (default 20).

Return JSON:
{"steps": [{"id": "...", "query_template": null, "arguments": null, "expression": null, "transform_code": null}],
 "input_schema": {"type": "object", "properties": {}, "required": []},
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

DATA_FLOW_USER_PROMPT = """GOAL:
{goal}

TOPOLOGY:
{topology}

AGENTS:
{agents}

ACTIVITIES:
{activities}

{wiring}"""

INPUT_SCHEMA_SYSTEM_PROMPT = """You design the run form of a workflow and one example payload for it.

Rules:
- Input names are fixed: never rename, add or remove an input.
- For each input give type, a short "label", a one-sentence "description", and where useful format, enum, example, minimum/maximum and items.
- An input marked bound_to_activity_parameter follows that activity parameter's schema exactly (type, enum, format, bounds).
- "example_payload" is ONE coherent, realistic scenario: every value consistent with the others, no placeholder values ("string", "example", "test", "TBD", "xxx"), and no file inputs.

Return JSON:
{"properties": {"input_name": {"type": "string", "label": "...", "description": "..."}},
 "required": ["input_name"],
 "example_payload": {"input_name": "value"},
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

WORKFLOW_GUARDRAIL_SYSTEM_PROMPT = """You review the safety of a workflow plan: its gates, its data exposure and its policies.

Report:
- input_gates: the step ids that screen incoming content;
- output_gates: the step ids that check what leaves the workflow;
- missing_gates: gates the workflow lacks, each {"where", "why"};
- data_exposure: each place sensitive data flows, {"from": "step id or input", "to": "step id or external system", "risk": "..."};
- step_policies: per step, {"step_id", "max_retries", "on_failure": "halt | skip | fallback", "requires_review": false};
- workflow_policy: {"pii_policy": "allow | redact | refuse", "max_total_steps": 50, "halt_on": ["..."], "audit": true}.

Return JSON:
{"input_gates": [], "output_gates": [], "missing_gates": [], "data_exposure": [], "step_policies": [],
 "workflow_policy": {"pii_policy": "allow", "max_total_steps": 50, "halt_on": [], "audit": true},
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

WORKFLOW_GUARDRAIL_USER_PROMPT = """GOAL:
{goal}

DAG:
{dag}

AGENTS:
{agents}

EXTERNAL SYSTEMS:
{connector_detail}"""

# =========================================================================== rule selection
RULE_SELECTION_SYSTEM_PROMPT = """You choose which optional platform rules apply to an agent or a workflow.

Rules:
- Choose only from the selectable rules, by their exact id. Never invent a rule.
- Never choose an always-on rule: those apply anyway.
- Choose a rule only when it fits what the subject does or the data it handles.

Return JSON:
{"selected": [{"rule_id": "...", "reason": "..."}],
 "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

AGENT_RULE_SELECTION_USER_PROMPT = """AGENT:
{subject}

ALWAYS-ON RULES (already applied):
{always_on}

SELECTABLE RULES (id / name / summary / description):
{selectable}"""

WORKFLOW_RULE_SELECTION_USER_PROMPT = """WORKFLOW:
{subject}

ALWAYS-ON RULES (already applied):
{always_on}

SELECTABLE RULES (id / name / summary / description):
{selectable}"""

# =========================================================================== refine with AI
REVISION_INTENT_SYSTEM_PROMPT = """You translate a user's instruction about an existing workflow into edit operations. You do not apply them.

Operations (each an object with "op"):
- add_step: {"op": "add_step", "step": {...full step...}, "after": "step id" | "before": "step id" | "branch": {"from": "condition step id", "on": "true | false"}}
- remove_step: {"op": "remove_step", "step_id": "..."}
- update_step: {"op": "update_step", "step_id": "...", "changes": {...fields; "config" is merged, not replaced...}}
- rename_step: {"op": "rename_step", "step_id": "...", "new_id": "...", "name": "..."}
- move_step: {"op": "move_step", "step_id": "...", "after": "step id"}
- set_next_steps: {"op": "set_next_steps", "step_id": "...", "next_steps": []}
- set_parallel_group: {"op": "set_parallel_group", "step_ids": [], "group": "name or null"}
- set_entry_step: {"op": "set_entry_step", "step_id": "..."}
- update_workflow: {"op": "update_workflow", "changes": {"name", "description", ...}}
- upsert_input: {"op": "upsert_input", "name": "...", "schema": {...}, "required": false}
- remove_input: {"op": "remove_input", "name": "..."}

Variables are {{input_name}} and {{step_<id>_output.field}}; only reference steps that run earlier.

<<CONDITION_CONTRACT>>

<<TRANSFORM_CONTRACT>>

When the fault is in an activity's code, do not rewrite the step: add a code_fixes entry {"step_id", "tool_name", "problem", "change"} and the code is rebuilt.
Ask ONE clarifying question only when the instruction is truly ambiguous; otherwise make the smallest change that does what was asked.

Return JSON:
{"operations": [], "code_fixes": [], "question": null, "summary": "one sentence describing the change", "reasoning": "..."}""" + _SINGLE_DECISION_CONTRACT

REVISION_INTENT_USER_PROMPT = """WORKFLOW DEFINITION:
{definition}

KNOWN ISSUES:
{issues}

AGENTS:
{agents}

ACTIVITIES:
{activities}

CONNECTORS:
{connectors}

EARLIER CHANGES IN THIS SESSION:
{history}

FOCUS:
{focus}

DIAGNOSIS OF THE LAST RUN:
{diagnosis}

INSTRUCTION:
{instruction}"""

REVISION_REPAIR_ADDENDUM = """

REPAIR ROUND: your previous operations could not be applied or left the workflow invalid; the problems are listed in the request.
Return the COMPLETE corrected list of operations, applied to the ORIGINAL workflow (not on top of your previous attempt)."""


def _with_sandbox_contracts() -> None:
    from app.services.workflow_engine.expression_sandbox import CONDITION_CONTRACT, TRANSFORM_CONTRACT

    g = globals()
    for name in list(g):
        if name.endswith("_PROMPT") and isinstance(g[name], str):
            g[name] = g[name].replace("<<CONDITION_CONTRACT>>", CONDITION_CONTRACT) \
                .replace("<<TRANSFORM_CONTRACT>>", TRANSFORM_CONTRACT)


_with_sandbox_contracts()
