"""``DataContractLayer``: decides, once, every record the workflow passes between steps —
names, typed and described JSON Schemas, and the capability that produces each one (or
``run_input``). Activities, agents, wiring and run inputs are then built to it.

Names are decided once because a real run needed five hand revisions to make
``annual_turnover`` and ``annual_turnover_gbp`` meet. Without a contract everything
still works, inferring shapes from the capabilities.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS
from app.layers.workflow.base import WorkflowDecisionLayer

logger = logging.getLogger(__name__)

RUN_INPUT = "run_input"
_NAME = re.compile(r"^[a-z][a-z0-9_]{1,60}$")
_TYPES = ("object", "array", "string", "number", "integer", "boolean", "null")

DATA_CONTRACT_SYSTEM_PROMPT = """You design the data contract of a workflow: every record its steps pass to each other.

A record is one named JSON object with a JSON Schema. Each record has exactly one origin: the capability that
produces it, or "run_input" when the person starting the run provides it.

Rules:
- One name per fact. If two steps mean the same thing, they use the same record and field names; never create
  "turnover" and "annual_turnover_gbp" for one value.
- Names are lower_snake_case. Every field has a type and a description that states its meaning and unit
  (e.g. "Annual turnover in GBP, before tax"). Arrays have "items"; objects have "properties".
- Every agent and activity capability produces exactly ONE record. A screening, validation or gate step produces a
  verdict record (e.g. {"passed": boolean, "reasons": [string]}), not a copy of the data it checked.
- A capability consumes only records produced before it runs (by a capability it depends on, directly or
  indirectly) or run inputs.
- Usually there is ONE run-input record holding everything the person provides.
- Connector capabilities may produce a record (what the system returns) or none.

Return JSON:
{"records": [{"name": "snake_case", "origin": "run_input" | "<capability id>", "description": "what it is",
              "schema": {"type": "object", "properties": {...}, "required": [...]}}],
 "bindings": [{"capability_id": "...", "consumes": ["record names"], "produces": "record name or null"}],
 "reasoning": "one or two sentences"}"""

DATA_CONTRACT_USER_PROMPT = """WORKFLOW GOAL:
{goal}

CAPABILITIES (in planned order):
{capabilities}

Design the data contract."""


def _clean_schema(schema: Any) -> Optional[Dict[str, Any]]:
    try:
        from app.workflow_inputs.designer import clean_schema

        out = clean_schema(schema)
    except Exception:  # noqa: BLE001
        out = schema if isinstance(schema, dict) else None
    if isinstance(out, dict) and out.get("properties") and out.get("type") != "object":
        out["type"] = "object"
    return out


def _schema_problems(record: str, schema: Any, path: str = "") -> List[str]:
    where = f"{record}{('.' + path) if path else ''}"
    if not isinstance(schema, dict):
        return [f"Record '{where}' has no valid type."]
    t = schema.get("type")
    types = t if isinstance(t, list) else [t]
    if not any(x in _TYPES for x in types):
        return [f"Record '{where}' has no valid type."]
    out: List[str] = []
    if "object" in types:
        props = schema.get("properties") or {}
        if not props:
            out.append(f"Record '{where}' is an object with no properties — list its fields.")
        for name, prop in props.items():
            if not isinstance(prop, dict) or not str(prop.get("description") or "").strip():
                out.append(f"Field '{where}.{name}' has no description (meaning and unit).")
            out += _schema_problems(record, prop, f"{path + '.' if path else ''}{name}")
        for r in schema.get("required") or []:
            if r not in props:
                out.append(f"Record '{where}' requires '{r}', which is not one of its properties.")
    if "array" in types:
        items = schema.get("items")
        if not isinstance(items, dict):
            out.append(f"Record '{where}' is a list without an item schema.")
        else:
            out += _schema_problems(record, items, f"{path}[]" if path else "[]")
    return out


def _ancestors(capabilities: List[Any]) -> Dict[str, Set[str]]:
    deps = {c.id: set(c.depends_on or []) for c in capabilities}
    out: Dict[str, Set[str]] = {}
    for cid in deps:
        seen: Set[str] = set()
        todo = list(deps[cid])
        while todo:
            d = todo.pop()
            if d in seen or d not in deps:
                continue
            seen.add(d)
            todo += list(deps[d])
        out[cid] = seen
    return out


def check_contract(contract: Optional[Dict[str, Any]], capabilities: List[Any]) -> List[str]:
    if not contract or not contract.get("records"):
        return ["The contract defines no records."]
    caps = {c.id: c for c in capabilities}
    records = {r["name"]: r for r in contract["records"]}
    bindings = {b["capability_id"]: b for b in contract.get("bindings") or []}
    anc = _ancestors(capabilities)
    problems: List[str] = []
    for r in contract["records"]:
        if not _NAME.match(r["name"]):
            problems.append(f"Record name '{r['name']}' is not snake_case.")
        if r.get("origin") != RUN_INPUT and r.get("origin") not in caps:
            problems.append(f"Record '{r['name']}' has origin '{r.get('origin')}', which is neither run_input nor a "
                            f"capability.")
        problems += _schema_problems(r["name"], r.get("schema"))
    produced: Dict[str, str] = {}
    for cid, cap in caps.items():
        b = bindings.get(cid)
        if b is None:
            problems.append(f"Capability '{cid}' has no binding.")
            continue
        p = b.get("produces")
        if p:
            if p not in records:
                problems.append(f"'{cid}' produces '{p}', which is not defined.")
            elif records[p].get("origin") != cid:
                problems.append(f"'{cid}' produces '{p}', but that record's origin is '{records[p].get('origin')}'.")
            if p in produced:
                problems.append(f"'{p}' is produced twice ('{produced[p]}' and '{cid}').")
            produced[p] = cid
        elif cap.kind in ("agent", "activity"):
            problems.append(f"'{cid}' ({cap.kind}) produces no record; every agent and activity produces one.")
        for c in b.get("consumes") or []:
            if c not in records:
                problems.append(f"'{cid}' consumes '{c}', which is not defined.")
            elif c == p:
                problems.append(f"'{cid}' consumes the record it produces ('{c}').")
            else:
                origin = records[c].get("origin")
                if origin in caps and origin != cid and cid in anc.get(origin, set()):
                    problems.append(f"'{cid}' consumes '{c}' from '{origin}', which runs after it.")
    for r in contract["records"]:
        origin = r.get("origin")
        if origin in caps and (bindings.get(origin) or {}).get("produces") != r["name"]:
            problems.append(f"Record '{r['name']}' names '{origin}' as its origin, but '{origin}' does not produce "
                            f"it.")
    return problems


def _link_order(capabilities: List[Any], contract: Dict[str, Any]) -> List[str]:
    records = {r["name"]: r for r in contract.get("records") or []}
    caps = {c.id: c for c in capabilities}
    notes: List[str] = []
    for b in contract.get("bindings") or []:
        consumer = caps.get(b["capability_id"])
        if consumer is None:
            continue
        for rec in b.get("consumes") or []:
            producer = (records.get(rec) or {}).get("origin")
            if producer not in caps or producer == consumer.id:
                continue
            anc = _ancestors(capabilities)
            if producer in anc.get(consumer.id, set()):
                continue
            if consumer.id in anc.get(producer, set()):
                continue  # would make a cycle; check_contract reports it
            consumer.depends_on = list(consumer.depends_on or []) + [producer]
            notes.append(f"'{consumer.id}' now runs after '{producer}' (it reads '{rec}')")
    return notes


class DataContractLayer(WorkflowDecisionLayer):
    name = "data_contract"
    label = "Decide the data each step passes on"
    phase = "data_contract"
    process_view = "data_flow"
    timeout_ms = LONG_TIMEOUT_MS
    temperature = 0.1
    max_repairs = 2
    status_message = "Deciding the records each step reads and returns…"

    def should_run(self, ctx: PipelineContext) -> bool:
        return super().should_run(ctx) and bool(ctx.workflow_spec.capabilities)

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        spec = ctx.workflow_spec
        rows = [{"id": c.id, "name": c.name, "purpose": c.purpose, "kind": c.kind or "agent", "needs": c.inputs,
                 "gives": c.outputs, "depends_on": c.depends_on} for c in spec.capabilities or []]
        return DATA_CONTRACT_SYSTEM_PROMPT, DATA_CONTRACT_USER_PROMPT.format(
            goal=spec.goal, capabilities=json.dumps(rows, ensure_ascii=False, indent=1))

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        spec = ctx.workflow_spec
        records = []
        for r in data.get("records") or []:
            if not isinstance(r, dict) or not r.get("name"):
                continue
            records.append({"name": str(r["name"]).strip(), "origin": str(r.get("origin") or RUN_INPUT).strip(),
                            "description": str(r.get("description") or "")[:500],
                            "schema": _clean_schema(r.get("schema")) or {}})
        bindings = []
        for b in data.get("bindings") or []:
            if not isinstance(b, dict) or not b.get("capability_id"):
                continue
            produces = b.get("produces")
            if produces in ("null", "", "none"):
                produces = None
            bindings.append({"capability_id": b["capability_id"],
                             "consumes": [str(c) for c in b.get("consumes") or [] if c],
                             "produces": produces})
        spec.data_contract = {"records": records, "bindings": bindings}
        ordering = _link_order(spec.capabilities or [], spec.data_contract)
        by_cap = {b["capability_id"]: b for b in bindings}
        for c in spec.capabilities or []:
            b = by_cap.get(c.id)
            if b is None:
                continue
            c.inputs = list(b["consumes"])
            c.outputs = [b["produces"]] if b["produces"] else []
        ctx.emit("data_contract", {
            "records": [{"name": r["name"], "origin": r["origin"], "description": r["description"],
                         "fields": list(((r.get("schema") or {}).get("properties") or {}).keys())} for r in records],
            "bindings": bindings, "ordering": ordering, "reasoning": data.get("reasoning")})

    def postconditions(self, ctx: PipelineContext) -> List[str]:
        return check_contract(ctx.workflow_spec.data_contract, ctx.workflow_spec.capabilities or [])

    def fallback(self, ctx: PipelineContext) -> None:
        ctx.workflow_spec.data_contract = None


# --------------------------------------------------------------------------- read helpers
def contract_of(spec: Any) -> Optional[Dict[str, Any]]:
    c = getattr(spec, "data_contract", None)
    return c if isinstance(c, dict) and c.get("records") else None


def _binding(spec: Any, cap_id: str) -> Optional[Dict[str, Any]]:
    c = contract_of(spec)
    if not c:
        return None
    return next((b for b in c.get("bindings") or [] if b["capability_id"] == cap_id), None)


def record_schema(spec: Any, name: str) -> Optional[Dict[str, Any]]:
    c = contract_of(spec)
    rec = next((r for r in (c or {}).get("records") or [] if r["name"] == name), None)
    return rec.get("schema") if rec else None


def _record(spec: Any, name: str) -> Optional[Dict[str, Any]]:
    c = contract_of(spec)
    return next((r for r in (c or {}).get("records") or [] if r["name"] == name), None)


def record_ref(spec: Any, name: str) -> str:
    rec = _record(spec, name)
    if rec is None or rec.get("origin") == RUN_INPUT:
        return f"{{{{{name}}}}}"
    return f"{{{{step_{rec['origin']}_output.{name}}}}}"


def output_schema_for(spec: Any, cap_id: str) -> Optional[Dict[str, Any]]:
    b = _binding(spec, cap_id)
    if not b or not b.get("produces"):
        return None
    name = b["produces"]
    return {"type": "object", "properties": {name: record_schema(spec, name) or {"type": "object"}},
            "required": [name], "description": f"An object holding the '{name}' record."}


def input_schema_for(spec: Any, cap_id: str) -> Optional[Dict[str, Any]]:
    b = _binding(spec, cap_id)
    if not b:
        return None
    names = list(b.get("consumes") or [])
    return {"type": "object", "properties": {n: record_schema(spec, n) or {"type": "object"} for n in names},
            "required": names}


def run_input_fields(spec: Any) -> List[Dict[str, Any]]:
    c = contract_of(spec)
    out = []
    for r in (c or {}).get("records") or []:
        if r.get("origin") != RUN_INPUT:
            continue
        out.append({"name": r["name"], "type": "object", "required": True,
                    "label": r["name"].replace("_", " ").capitalize(), "description": r.get("description") or "",
                    "schema": r.get("schema") or {}})
    return out


def design_block(spec: Any, cap: Any) -> str:
    b = _binding(spec, getattr(cap, "id", None))
    if not b:
        return ""
    consumed = {n: {"ref": record_ref(spec, n), "description": (_record(spec, n) or {}).get("description"),
                    "schema": record_schema(spec, n)} for n in b.get("consumes") or []}
    output = output_schema_for(spec, cap.id)
    return ("\n\n## DATA CONTRACT (mandatory)\n"
            "This step reads these records:\n" + json.dumps(consumed, ensure_ascii=False)[:6000]
            + "\n\nIt must return exactly this object:\n" + json.dumps(output, ensure_ascii=False)[:6000]
            + "\n\nWrite this contract into agent_instructions (what it reads, the exact object it returns) and into "
              "output_contract_detail.")


def wiring_block(spec: Any) -> str:
    c = contract_of(spec)
    if not c:
        return ""
    rows = {b["capability_id"]: {"reads": {n: record_ref(spec, n) for n in b.get("consumes") or []},
                                 "returns": b.get("produces")} for b in c.get("bindings") or []}
    return ("\n\nDATA CONTRACT — every step reads and returns exactly these records; wire them with these "
            "references:\n" + json.dumps(rows, ensure_ascii=False)[:8000])
