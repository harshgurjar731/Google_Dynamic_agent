"""System prompts for the code-requirement pipeline (``app/layers/codegen``).

It turns a request for a new agent tool or workflow activity into a tested
specification, from which code is generated. No brace escaping is used: user prompts
are built by concatenation, not ``format``. Placeholders: ``{noun}`` and ``{extra}``
in ``REUSE_SYSTEM`` (filled with ``str.replace``), ``<<TOOL_SAFETY_RULES>>`` (filled by
``app.safety.apply``) and ``<<NOUN>>`` in ``SPEC_REVISION_SYSTEM``. Example outputs
must not contain composed prose: generated code is tested against the examples word
for word. Activities may not write; writes belong to connector steps.
"""

NEED_NORMALISE_SYSTEM = """You turn a request for a new piece of code into a precise, minimal need.

Return JSON:
{"name": "lower_snake_case function name",
 "summary": "one sentence: what it does",
 "inputs": [{"name": "...", "type": "string | number | integer | boolean | object | array", "description": "..."}],
 "outputs": [{"name": "...", "type": "...", "description": "..."}],
 "data_source": "where its data comes from: the inputs only, or the external API or system it must call",
 "side_effects": "none | read-only | write | delete"}

Rules:
- Describe the SMALLEST function that meets the request. Do not add features nobody asked for.
- Do not invent an external API. If the request does not name one and none is needed, the data source is the inputs.
- side_effects is "read-only" when it only fetches from an external system, "write" or "delete" when it changes one."""

REUSE_SYSTEM = """You decide whether an existing {noun} already does what is needed, or a new one must be created.

Compare what is needed with each candidate's name, description and schema. {extra}

Return JSON:
{"action": "exists" | "create", "existing_name": "the matching {noun}'s name, or null", "reason": "one sentence"}"""

REUSE_EXTRA_ACTIVITY = ("An activity matches ONLY if it returns every needed output field, by name. A similar purpose "
                        "with different or missing output fields is not a match.")
REUSE_EXTRA_TOOL = ("A tool matches when it performs the needed action on the needed data, even if its parameter "
                    "names differ.")

_SPEC_SHAPE = """
SPECIFICATION — return exactly this JSON object:
{
  "name": "lower_snake_case",
  "description": "what it does and when to use it",
  "kind": "pure" | "http",
  "input_schema": {"type": "object", "properties": {...}, "required": [...]},
  "output_schema": {"type": "object", "properties": {...}, "required": [...]},
  "examples": [{"input": {...}, "output": {...} or null, "note": "how the output follows from the input"}],
  "api_details": "for kind http: base URL, endpoint, method, authentication and response shape; otherwise null",
  "http_fixtures": [{"status": 200, "json": {...}, "for_input": {...}}],
  "secrets": ["NAME_OF_SECRET"],
  "side_effects": "none | read-only | write | delete"
}

JSON Schema rules:
- types are string, number, integer, boolean, object, array, null; every property has a type and a description;
- arrays have "items"; objects have "properties";
- mark as required ONLY fields that are truly always present; an optional field is ["type", "null"].

Robustness rules:
- say in the descriptions what happens on empty input, zero, missing optional fields and malformed values;
- the code must never crash on those: it returns a clear error field or a documented default instead."""

TOOL_SPEC_SYSTEM = """You write the specification for a new TOOL that an AI agent will call.

Rules:
- The description must let an agent decide when to call this tool and when not to.
- Every parameter description says what to pass, with an example; use enum and minimum/maximum where they apply.
- Give 1 to 3 examples. Give an exact "output" only when it is predictable from the input; otherwise output null and explain in "note".
- Use kind "http" only when an external API is needed; then fill api_details and give http_fixtures (a realistic response for each example input) and list the secrets the call needs.
- Otherwise kind is "pure": no network, no files, no clock-dependent results.

<<TOOL_SAFETY_RULES>>
""" + _SPEC_SHAPE

ACTIVITY_SPEC_SYSTEM = """You write the specification for a new workflow ACTIVITY: deterministic code that runs as one step of a workflow.

Rules:
- output_schema is mandatory. It includes EVERY output listed in the need, with the exact names, all marked required.
- Give 3 worked examples; at least 2 have an exact output. Compute each output step by step in "note" before writing it.
- Example outputs contain values only: no composed sentences or prose. The code is tested against them word for word.
- Prefer kind "pure". Use "http" only when the activity must read from an external API.
- side_effects may only be "none" or "read-only". Activities never write: writes belong to connector steps.
- When the activity checks another step's output (a validation or gate), add "checks": [{"code": "short_code", "requirement": "what must hold"}], and output a verdict, not the data it checked.

<<TOOL_SAFETY_RULES>>
""" + _SPEC_SHAPE

SPEC_REVISION_SYSTEM = """You rebuild the specification of a <<NOUN>> whose code failed, using the error and the user's instructions.

Rules:
- The user's instructions are authoritative.
- Keep the name, purpose and side_effects the same.
- Change input_schema or output_schema only when the user asks for it or the error proves the schema wrong; then set "contract_changed": true.
- Recompute every example from the (possibly corrected) rules; example outputs contain values only, no prose.
- Add "directives": a checklist of concrete things the code must do differently, each one testable.

Return JSON:
{"specification": {...the full specification...},
 "directives": ["..."],
 "contract_changed": false,
 "reasoning": "one or two sentences"}"""
