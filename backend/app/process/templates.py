"""Process templates: the JSON Schema every process document follows.

Holds the built-in v1+v2+v3 schema and its worked examples, schema inference from an
example, blank skeletons, and scoped, versioned template storage with inheritance up
the classification tree (subprocess → process → subdomain → domain → industry →
global). The built-in template is owned by code and re-synced at boot; the v2
additions are optional and v3 adds a second accepted shape for controls and KPIs, so
v1/v2 documents stay valid. The examples are files: a missing one fails the import.
"""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.process.models import ProcessTemplate

logger = logging.getLogger(__name__)

SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
_ID_PATTERN = "^[a-z0-9][a-z0-9_.-]*$"
_ID = {"type": "string", "pattern": _ID_PATTERN, "description": "lower_snake_case id"}
_STR_LIST = {"type": "array", "items": {"type": "string"}}
BUILTIN_NAME = "Standard process template"
GLOBAL = None
EXAMPLES_DIR = Path(__file__).resolve().parent / "examples"


def _enum(*values: str, description: str = "") -> Dict[str, Any]:
    out: Dict[str, Any] = {"type": "string", "enum": list(values)}
    if description:
        out["description"] = description
    return out


def _obj(properties: Dict[str, Any], required: Optional[List[str]] = None, description: str = "") -> Dict[str, Any]:
    out: Dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        out["required"] = required
    if description:
        out["description"] = description
    return out


def _list_of(item: Dict[str, Any], min_items: int = 0, description: str = "") -> Dict[str, Any]:
    out: Dict[str, Any] = {"type": "array", "items": item}
    if min_items:
        out["minItems"] = min_items
    if description:
        out["description"] = description
    return out


# --------------------------------------------------------------------------- v1
_OUTCOME = _obj({"label": {"type": "string"}, "condition": {"type": "string"}, "next_stage": _ID},
                ["label"], "One possible result of the decision and where the process goes next.")
_STAGE = _obj({
    "id": _ID,
    "name": {"type": "string"},
    "purpose": {"type": "string"},
    "actor_type": _enum("agent", "human", "system", description="Who performs the stage."),
    "actor": {"type": "string", "description": "The actor id or role that performs it."},
    "inputs": _STR_LIST,
    "outputs": _STR_LIST,
    "depends_on": _list_of(_ID, description="Stages that must all finish first."),
    "controls": _list_of(_ID, description="Ids of the controls applied at this stage."),
    "decision": _obj({"question": {"type": "string"}, "outcomes": _list_of(_OUTCOME, 2)}, ["outcomes"]),
}, ["id", "name", "purpose", "actor_type"])

_LEGACY_CONTROL = _obj({"id": _ID, "description": {"type": "string"}, "mandatory": {"type": "boolean"},
                        "applies_to": _list_of(_ID), "regulation": {"type": "string"}},
                       ["id", "description", "mandatory"])
_LEVELED_CONTROL = _obj({"id": _ID, "description": {"type": "string"}, "applies_to": _list_of(_ID, 1),
                         "regulation": {"type": "string"}}, ["id", "description", "applies_to"])
_LEGACY_KPI = _obj({"name": {"type": "string"}, "target": {"type": "string"}, "description": {"type": "string"},
                    "applies_to": _list_of(_ID)}, ["name"])
_LEVELED_KPI = _obj({"name": {"type": "string"}, "target": {"type": "string"}, "description": {"type": "string"},
                     "applies_to": _list_of(_ID)}, ["name", "target"])


def _leveled_section(legacy: Dict[str, Any], leveled: Dict[str, Any], description: str) -> Dict[str, Any]:
    """Accept the v1/v2 list or the v3 {business, technical} object. "object" comes first for skeletons."""
    return {"type": ["object", "array"], "description": description, "items": legacy,
            "properties": {"business": _list_of(leveled, 1, "Business level: required, always enforced."),
                           "technical": _list_of(leveled, description="Technical level: optional, advisory.")},
            "required": ["business"], "additionalProperties": False}


DEFAULT_SCHEMA: Dict[str, Any] = {
    "$schema": SCHEMA_DIALECT,
    "title": "Process document",
    "description": "A business process: its objective, stages, controls, risks and data, used to ground the design "
                   "of agents and workflows.",
    "type": "object",
    "required": ["template_version", "process", "classification", "objective", "stages"],
    "properties": {
        "template_version": {"type": "string", "pattern": "^[0-9]+(\\.[0-9]+)*$"},
        "process": _obj({"id": _ID, "name": {"type": "string"}, "level": _enum("process", "subprocess"),
                         "parent_process": _ID, "description": {"type": "string"}}, ["id", "name", "level"]),
        "classification": _obj({"industry": {"type": "string"}, "domain": {"type": "string"},
                                "subdomain": {"type": "string"}, "process": {"type": "string"},
                                "subprocess": {"type": "string"}}, ["industry", "domain"]),
        "objective": {"type": "string", "minLength": 10},
        "scope": _obj({"in_scope": _STR_LIST, "out_of_scope": _STR_LIST}),
        "triggers": _list_of(_obj({"id": _ID, "type": {"type": "string"}, "description": {"type": "string"}},
                                  ["description"])),
        "actors": _list_of(_obj({"id": _ID, "name": {"type": "string"},
                                 "type": _enum("human", "system", "agent", "external"), "role": {"type": "string"}},
                                ["id", "name"])),
        "stages": _list_of(_STAGE, 1),
        "controls": _leveled_section(_LEGACY_CONTROL, _LEVELED_CONTROL,
                                     "Controls the process must apply (v3: business and technical)."),
        "exceptions": _list_of(_obj({"id": _ID, "description": {"type": "string"}, "applies_to": _list_of(_ID),
                                     "handling": {"type": "string"}}, ["id", "description"])),
        "risks": _list_of(_obj({"id": _ID, "description": {"type": "string"},
                                "likelihood": _enum("low", "medium", "high"), "impact": _enum("low", "medium", "high"),
                                "mitigation": {"type": "string"}, "applies_to": _list_of(_ID)},
                               ["id", "description"])),
        "regulations": _list_of(_obj({"id": _ID, "name": {"type": "string"}, "requirement": {"type": "string"},
                                      "jurisdiction": {"type": "string"}}, ["id", "name"])),
        "data_entities": _list_of(_obj({"name": {"type": "string"}, "description": {"type": "string"},
                                        "classification": _enum("public", "internal", "financial", "pii"),
                                        "fields": _STR_LIST, "produced_by": _list_of(_ID)}, ["name"])),
        "kpis": _leveled_section(_LEGACY_KPI, _LEVELED_KPI, "How success is measured (v3: business and technical)."),
        "glossary": _list_of(_obj({"term": {"type": "string"}, "definition": {"type": "string"}},
                                  ["term", "definition"])),
    },
    "if": {"properties": {"template_version": {"pattern": "^3"}}, "required": ["template_version"]},
    "then": {
        "required": ["controls", "kpis"],
        "properties": {
            "controls": {"type": "object"},
            "kpis": {"type": "object"},
            "stages": {"items": {"properties": {"decision": {"properties": {"outcomes": {"items": {
                "required": ["label", "condition", "next_stage"]}}}}}}},
        },
    },
}

# --------------------------------------------------------------------------- v2 (all optional)
V2_PROPERTIES: Dict[str, Any] = {
    "recommendation": _obj({"id": {"type": "string"}, "pain_point": {"type": "string"},
                            "description": {"type": "string"}, "benefits": _STR_LIST, "assumptions": _STR_LIST}),
    "intervention": _obj({"implementation_type": _enum("agent", "workflow", "agentic_workflow", "workflow_config",
                                                       "tool", "integration", "analytics", "rpa",
                                                       "manual_process_change", "not_ai"),
                          "category": {"type": "string"}, "mode": {"type": "string"},
                          "description": {"type": "string"}}),
    "evidence": _obj({"source": {"type": "string"}, "type": {"type": "string"},
                      "confidence": _enum("low", "medium", "high")}),
    "value": _obj({"metrics_impacted": _STR_LIST, "expected_benefits": _STR_LIST, "estimate": {"type": "string"}}),
    "feasibility": _obj({"rating": _enum("low", "medium", "high"), "notes": {"type": "string"}}),
    "execution_profile": _obj({
        "workflow_determinism": _enum("fixed_steps", "variable_steps", "open_ended"),
        "interaction_mode": _enum("autonomous", "user_dialogue", "embedded_assist", "batch"),
        "trigger": _obj({"type": _enum("user_request", "event", "schedule", "api_call", "document_arrival"),
                         "description": {"type": "string"}}),
        "task_horizon": _enum("single_step", "few_steps", "many_steps", "long_running", "multi_day"),
        "input_variability": _enum("fixed_schema", "semi_structured", "mixed_formats", "unstructured"),
        "memory_need": _enum("none", "session", "case", "long_term"),
        "volume": {"type": "string"}, "latency": {"type": "string"},
    }),
    "integrations": _obj({
        "systems": _list_of(_obj({"id": _ID, "name": {"type": "string"},
                                  "access": _enum("read", "write", "read_write"), "description": {"type": "string"}},
                                 ["id", "name"])),
        "connectors": _list_of(_obj({"id": _ID, "name": {"type": "string"}, "target": {"type": "string"},
                                     "operations": _STR_LIST, "requires_approval": {"type": "boolean"}},
                                    ["id", "name"])),
        "third_party_services": _list_of(_obj({"id": _ID, "name": {"type": "string"},
                                               "purpose": {"type": "string"}}, ["id", "name"])),
    }),
    "knowledge": _obj({"sources": _list_of(_obj({"name": {"type": "string"}, "type": {"type": "string"},
                                                 "location": {"type": "string"}}, ["name"]))}),
    "data": _obj({"classification": _enum("public", "internal", "financial", "pii"), "residency": {"type": "string"},
                  "retention": {"type": "string"}}),
    "agent_design": _obj({"primary_type": _enum("task", "goal", "conversational", "none"),
                          "patterns": _STR_LIST, "agents": _list_of(_obj({"name": {"type": "string"},
                                                                          "role": {"type": "string"}}, ["name"]))}),
    "governance": _obj({
        "action_authority": _enum("read_only", "draft", "recommend", "write", "transact"),
        "reversibility": _enum("reversible", "correctable", "financial_impact", "irreversible"),
        "human_oversight": _obj({"model": _enum("human_in_the_loop", "human_on_the_loop", "human_out_of_the_loop",
                                                "not_applicable"),
                                 "applies_to": _enum("every_transaction", "exceptions_only", "sample",
                                                     "threshold_based"),
                                 "reviewer_role": {"type": "string"}, "threshold": {"type": "string"}}),
        "risk": _obj({"rating": _enum("low", "medium", "high", "critical")}),
        "responsible_ai_controls": _STR_LIST,
    }),
    "operations": _obj({"owner": {"type": "string"}, "sla": {"type": "string"}, "volume": {"type": "string"}}),
    "validation": _obj({"criteria": _STR_LIST, "method": {"type": "string"}}),
}
V2_STAGE_PROPERTIES: Dict[str, Any] = {
    "execution": _enum("agent", "activity", "human", "connector", "rule"),
    "uses": _list_of(_ID, description="Ids of the systems, connectors and services the stage uses."),
    "is_oversight_point": {"type": "boolean"},
}

DEFAULT_SCHEMA["properties"].update(copy.deepcopy(V2_PROPERTIES))
DEFAULT_SCHEMA["properties"]["stages"]["items"]["properties"].update(copy.deepcopy(V2_STAGE_PROPERTIES))
DEFAULT_SCHEMA["properties"]["exceptions"]["items"]["properties"]["escalate_to"] = {"type": "string"}
DEFAULT_SCHEMA["description"] += (" Template v2 adds optional intervention, execution, integration, governance and "
                                  "value sections; v3 splits controls and KPIs into business (enforced) and technical "
                                  "(advisory) levels.")


# --------------------------------------------------------------------------- examples
def _load_example(name: str) -> Dict[str, Any]:
    return json.loads((EXAMPLES_DIR / name).read_text(encoding="utf-8"))


DEFAULT_EXAMPLE: Dict[str, Any] = _load_example("residential_mortgage_approval.json")
KYC_ONBOARDING_EXAMPLE: Dict[str, Any] = _load_example("kyc_customer_onboarding.json")

DEFAULT_EXAMPLE_V1: Dict[str, Any] = {
    "template_version": "1.0",
    "process": {"id": "residential_mortgage_approval", "name": "Residential mortgage approval", "level": "process"},
    "classification": {"industry": "Banking, financial services & insurance", "domain": "Lending",
                       "subdomain": "Mortgages"},
    "objective": "Decide whether to offer a residential mortgage to an applicant, fairly and within policy.",
    "actors": [{"id": "applicant", "name": "Applicant", "type": "external"},
               {"id": "underwriter", "name": "Underwriter", "type": "human"}],
    "stages": [
        {"id": "intake", "name": "Application intake", "purpose": "Capture the application and documents.",
         "actor_type": "system", "outputs": ["application"]},
        {"id": "affordability", "name": "Affordability assessment", "purpose": "Check the applicant can afford it.",
         "actor_type": "agent", "inputs": ["application"], "outputs": ["affordability_result"],
         "depends_on": ["intake"], "controls": ["affordability_check"]},
        {"id": "decision", "name": "Credit decision", "purpose": "Approve, refer or decline.", "actor_type": "agent",
         "depends_on": ["affordability"],
         "decision": {"question": "Is the application within policy?",
                      "outcomes": [{"label": "approve"}, {"label": "refer", "next_stage": "manual_review"},
                                   {"label": "decline"}]}},
        {"id": "manual_review", "name": "Manual review", "purpose": "An underwriter decides referred cases.",
         "actor_type": "human", "actor": "underwriter"},
    ],
    "controls": [{"id": "affordability_check", "description": "Affordability is assessed before any offer.",
                  "mandatory": True, "applies_to": ["affordability"]}],
    "kpis": [{"name": "Time to decision", "target": "< 2 days"}],
}


# --------------------------------------------------------------------------- inference & skeletons
def _infer(value: Any) -> Dict[str, Any]:
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, (int, float)):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if isinstance(value, dict):
        return {"type": "object", "properties": {k: _infer(v) for k, v in value.items()},
                "required": list(value.keys())}
    if isinstance(value, list):
        items = [_infer(v) for v in value]
        if not items:
            return {"type": "array"}
        if all(i.get("type") == "object" for i in items):
            props: Dict[str, Any] = {}
            required = None
            for v, i in zip(value, items):
                for k, s in i["properties"].items():
                    props.setdefault(k, s)
                keys = set(v.keys())
                required = keys if required is None else required & keys
            return {"type": "array", "items": {"type": "object", "properties": props,
                                               "required": sorted(required or [])}}
        return {"type": "array", "items": items[0]}
    return {}


def infer_schema(example: Dict[str, Any], title: str = "Inferred process template") -> Dict[str, Any]:
    schema = _infer(example)
    schema["$schema"] = SCHEMA_DIALECT
    schema["title"] = title
    return schema


def skeleton_from_schema(schema: Any, name: str = "") -> Any:
    if not isinstance(schema, dict):
        return None
    if "enum" in schema and schema["enum"]:
        return schema["enum"][0]
    t = schema.get("type")
    if isinstance(t, list):
        t = t[0] if t else None
    if t == "object" or (t is None and "properties" in schema):
        return {k: skeleton_from_schema(v, k) for k, v in (schema.get("properties") or {}).items()}
    if t == "array":
        return [skeleton_from_schema(schema.get("items") or {"type": "string"}, name)]
    if t == "boolean":
        return True
    if t in ("number", "integer"):
        return 0
    return f"<{schema.get('description') or name or 'text'}>"


def check_schema(schema: Any) -> List[str]:
    if not isinstance(schema, dict):
        return ["The template must be a JSON object."]
    try:
        from jsonschema import Draft202012Validator

        Draft202012Validator.check_schema(schema)
    except Exception as exc:  # noqa: BLE001
        return [f"Not a valid JSON Schema (Draft 2020-12): {getattr(exc, 'message', exc)}"]
    t = schema.get("type")
    if t != "object" and not (isinstance(t, list) and "object" in t):
        return ["The template's root must describe an object (\"type\": \"object\")."]
    return []


def looks_like_schema(data: Any) -> bool:
    return isinstance(data, dict) and ("$schema" in data or (data.get("type") == "object"
                                                             and isinstance(data.get("properties"), dict)))


# --------------------------------------------------------------------------- scope
def scope_chain(concept_id: Optional[str]) -> List[Optional[str]]:
    if not concept_id:
        return [GLOBAL]
    from app.catalog import store as cstore

    chain: List[Optional[str]] = []
    try:
        for cid in cstore.ancestors(concept_id):
            if cid not in chain:
                chain.append(cid)
        c = cstore.get_concept(concept_id)
        if c and c["scheme_id"] == "process":
            dom = cstore.domain_of(concept_id)
            if dom:
                for cid in cstore.ancestors(dom):
                    if cid not in chain:
                        chain.append(cid)
    except Exception:  # noqa: BLE001
        chain = [concept_id]
    chain.append(GLOBAL)
    return chain


def scope_path(concept_id: Optional[str]) -> str:
    if not concept_id:
        return "All industries (global default)"
    from app.catalog import store as cstore

    try:
        labels = []
        for cid in cstore.tree_path(concept_id):
            c = cstore.get_concept(cid)
            labels.append(c["label"] if c else cid)
        return " › ".join(labels) or concept_id
    except Exception:  # noqa: BLE001
        return concept_id


# --------------------------------------------------------------------------- storage
def _session():
    from app.database import SessionLocal

    if SessionLocal is None:
        raise RuntimeError("The process knowledge database is unavailable.")
    return SessionLocal()


def _to_dict(row: ProcessTemplate, full: bool = True) -> Dict[str, Any]:
    out = {"id": row.id, "name": row.name, "version": row.version or 1, "description": row.description or "",
           "kind": row.kind or "schema", "concept_id": row.concept_id, "is_default": bool(row.is_default),
           "builtin": bool(row.builtin), "scope_path": scope_path(row.concept_id),
           "created_at": row.created_at.isoformat() if row.created_at else None}
    if full:
        try:
            out["schema"] = json.loads(row.schema)
        except (TypeError, ValueError):
            out["schema"] = {}
        try:
            out["example"] = json.loads(row.example) if row.example else None
        except (TypeError, ValueError):
            out["example"] = None
    return out


def _builtin_dict() -> Dict[str, Any]:
    return {"id": None, "name": BUILTIN_NAME, "version": 3, "description": DEFAULT_SCHEMA["description"],
            "kind": "schema", "concept_id": None, "is_default": True, "builtin": True,
            "scope_path": scope_path(None), "schema": copy.deepcopy(DEFAULT_SCHEMA),
            "example": copy.deepcopy(DEFAULT_EXAMPLE)}


def ensure_schema() -> None:
    try:
        from sqlalchemy import inspect, text

        from app.database import engine

        cols = {c["name"] for c in inspect(engine).get_columns("process_templates")}
        if cols and "concept_id" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE process_templates ADD COLUMN concept_id VARCHAR"))
    except Exception as exc:  # noqa: BLE001
        logger.debug("process template schema check skipped: %s", exc)


def ensure_builtin() -> Optional[Dict[str, Any]]:
    try:
        db = _session()
    except RuntimeError:
        return None
    try:
        row = db.query(ProcessTemplate).filter(ProcessTemplate.builtin.is_(True)).first()
        schema_text = json.dumps(DEFAULT_SCHEMA, ensure_ascii=False)
        example_text = json.dumps(DEFAULT_EXAMPLE, ensure_ascii=False)
        if row is None:
            row = ProcessTemplate(name=BUILTIN_NAME, version=1, description=DEFAULT_SCHEMA["description"],
                                  schema=schema_text, example=example_text, kind="schema", concept_id=None,
                                  is_default=False, builtin=True)
            db.add(row)
        elif row.schema != schema_text or row.example != example_text:
            row.schema, row.example, row.description = schema_text, example_text, DEFAULT_SCHEMA["description"]
        db.flush()
        active_global = db.query(ProcessTemplate).filter(ProcessTemplate.concept_id.is_(None),
                                                         ProcessTemplate.is_default.is_(True)).first()
        if active_global is None:
            row.is_default = True
        db.commit()
        db.refresh(row)
        return _to_dict(row, full=False)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("Built-in process template not ensured: %s", exc)
        return None
    finally:
        db.close()


def list_templates(concept_id: Optional[str] = None, every_scope: bool = False) -> List[Dict[str, Any]]:
    try:
        db = _session()
    except RuntimeError:
        return []
    try:
        q = db.query(ProcessTemplate)
        if not every_scope:
            q = q.filter(ProcessTemplate.concept_id == concept_id) if concept_id else \
                q.filter(ProcessTemplate.concept_id.is_(None))
        return [_to_dict(r, full=False) for r in q.order_by(ProcessTemplate.name, ProcessTemplate.version.desc())]
    finally:
        db.close()


def _active_by_scope() -> Dict[Optional[str], ProcessTemplate]:
    db = _session()
    try:
        rows = db.query(ProcessTemplate).filter(ProcessTemplate.is_default.is_(True)).all()
        db.expunge_all()
        return {r.concept_id: r for r in rows}
    finally:
        db.close()


def scopes() -> List[Dict[str, Any]]:
    try:
        active = _active_by_scope()
    except RuntimeError:
        return []
    return [{"concept_id": cid, "scope_path": scope_path(cid), "template": _to_dict(row, full=False)}
            for cid, row in active.items()]


def _fallback() -> Dict[str, Any]:
    return _builtin_dict()


def get_template(template_id: Optional[int] = None) -> Dict[str, Any]:
    try:
        db = _session()
    except RuntimeError:
        return _fallback()
    try:
        row = db.get(ProcessTemplate, int(template_id)) if template_id else None
        if row is None:
            row = db.query(ProcessTemplate).filter(ProcessTemplate.concept_id.is_(None),
                                                   ProcessTemplate.is_default.is_(True)).first()
        return _to_dict(row) if row is not None else _fallback()
    finally:
        db.close()


def find_template(template_id: int) -> Optional[Dict[str, Any]]:
    try:
        db = _session()
    except RuntimeError:
        return None
    try:
        row = db.get(ProcessTemplate, int(template_id))
        return _to_dict(row) if row is not None else None
    finally:
        db.close()


def template_for(concept_id: Optional[str] = None) -> Dict[str, Any]:
    try:
        active = _active_by_scope()
    except RuntimeError:
        return {**_fallback(), "applies_to": concept_id, "inherited": bool(concept_id)}
    for cid in scope_chain(concept_id):
        if cid in active:
            out = _to_dict(active[cid])
            out["applies_to"] = concept_id
            out["inherited"] = cid != concept_id
            return out
    return {**_fallback(), "applies_to": concept_id, "inherited": bool(concept_id)}


def default_template() -> Dict[str, Any]:
    return template_for(None)


def create_template(name: str, schema: Dict[str, Any], example: Any = None, kind: str = "schema",
                    description: str = "", make_default: bool = True, concept_id: Optional[str] = None) -> Dict[str, Any]:
    problems = check_schema(schema)
    if problems:
        raise ValueError(problems[0])
    db = _session()
    try:
        last = (db.query(ProcessTemplate).filter(ProcessTemplate.name == name,
                                                 ProcessTemplate.concept_id == concept_id if concept_id
                                                 else ProcessTemplate.concept_id.is_(None))
                .order_by(ProcessTemplate.version.desc()).first())
        row = ProcessTemplate(name=name, version=(last.version + 1) if last else 1, description=description or "",
                              schema=json.dumps(schema, ensure_ascii=False),
                              example=json.dumps(example, ensure_ascii=False) if example is not None else None,
                              kind=kind, concept_id=concept_id, is_default=False, builtin=False)
        db.add(row)
        db.flush()
        if make_default:
            q = db.query(ProcessTemplate).filter(ProcessTemplate.id != row.id)
            q = q.filter(ProcessTemplate.concept_id == concept_id) if concept_id else \
                q.filter(ProcessTemplate.concept_id.is_(None))
            q.update({ProcessTemplate.is_default: False}, synchronize_session=False)
            row.is_default = True
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    finally:
        db.close()


def set_default(template_id: int) -> Dict[str, Any]:
    db = _session()
    try:
        row = db.get(ProcessTemplate, int(template_id))
        if row is None:
            raise LookupError(f"Template {template_id} not found.")
        q = db.query(ProcessTemplate).filter(ProcessTemplate.id != row.id)
        q = q.filter(ProcessTemplate.concept_id == row.concept_id) if row.concept_id else \
            q.filter(ProcessTemplate.concept_id.is_(None))
        q.update({ProcessTemplate.is_default: False}, synchronize_session=False)
        row.is_default = True
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    finally:
        db.close()


def clear_scope(concept_id: Optional[str]) -> int:
    if not concept_id:
        raise ValueError("The global template cannot be cleared; choose another default instead.")
    db = _session()
    try:
        n = db.query(ProcessTemplate).filter(ProcessTemplate.concept_id == concept_id,
                                             ProcessTemplate.is_default.is_(True)) \
            .update({ProcessTemplate.is_default: False}, synchronize_session=False)
        db.commit()
        return n
    finally:
        db.close()


def delete_template(template_id: int) -> bool:
    db = _session()
    try:
        row = db.get(ProcessTemplate, int(template_id))
        if row is None:
            return False
        if row.builtin:
            raise ValueError("The built-in template cannot be deleted.")
        if row.is_default and row.concept_id is None:
            raise ValueError("The active global template cannot be deleted; make another one the default first.")
        db.delete(row)
        db.commit()
        return True
    finally:
        db.close()


def delete_for_concepts(concept_ids: List[str]) -> int:
    if not concept_ids:
        return 0
    db = _session()
    try:
        n = db.query(ProcessTemplate).filter(ProcessTemplate.concept_id.in_(list(concept_ids))) \
            .delete(synchronize_session=False)
        db.commit()
        return n
    finally:
        db.close()


def download_payload(template: Dict[str, Any], kind: str = "schema") -> Any:
    if kind == "schema":
        return template.get("schema") or {}
    if kind == "example":
        return template.get("example") or skeleton_from_schema(template.get("schema") or {})
    return skeleton_from_schema(template.get("schema") or {})
