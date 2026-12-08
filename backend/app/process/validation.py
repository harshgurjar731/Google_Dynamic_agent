"""The one checker for every place a process document enters.

Four passes (file, schema, meaning, placement), each run only when the one before it
produced a dict. Every problem carries its path, what was expected, what was found and
how to fix it. Unknown fields are warnings, so a template stricter than its documents
does not make a useful document unusable. It never raises.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from app.process import levels

logger = logging.getLogger(__name__)

_MAX_ISSUES = 200
_TRUNC = 160
_COSTLY_AUTHORITY = ("write", "transact")
_COSTLY_REVERSIBILITY = ("financial_impact", "irreversible")
_NO_OVERSIGHT = ("human_out_of_the_loop", "not_applicable", "", None)


def _cut(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= _TRUNC else text[:_TRUNC - 1] + "…"


def _issue(severity: str, code: str, path: str, message: str, expected: Any = "", found: Any = "",
           fix: str = "") -> Dict[str, Any]:
    return {"severity": severity, "code": code, "path": path or "(document)", "message": message,
            "expected": _cut(expected) if expected not in ("", None) else "",
            "found": _cut(found) if found not in ("", None) else "", "fix": fix}


def _path(parts: Any) -> str:
    out = ""
    for p in parts:
        if isinstance(p, int):
            out += f"[{p}]"
        else:
            out += f".{p}" if out else str(p)
    return out


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


# --------------------------------------------------------------------------- pass 1: the file
def _decode(raw: Any, max_kb: int) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    if isinstance(raw, (dict, list)):
        return None, []
    if isinstance(raw, (bytes, bytearray)):
        size = len(raw)
        try:
            text = bytes(raw).decode("utf-8-sig")
        except UnicodeDecodeError:
            return None, [_issue("error", "encoding", "", "The file is not UTF-8 text. Save it as UTF-8 JSON and "
                                 "upload it again.", "UTF-8 text", "binary or another encoding",
                                 "Re-save the file as UTF-8.")]
    else:
        text = str(raw or "")
        size = len(text.encode("utf-8"))
    if size > max_kb * 1024:
        return None, [_issue("error", "too_large", "", f"The file is {size // 1024} KB; the limit is {max_kb} KB.",
                             f"<= {max_kb} KB", f"{size // 1024} KB",
                             "Split the process into subprocesses or remove embedded content.")]
    if not text.strip():
        return None, [_issue("error", "empty", "", "The file is empty.", "a JSON object", "nothing",
                             "Upload a process document, or download the template to start from.")]
    return text, []


def _syntax_hint(text: str, exc: json.JSONDecodeError) -> str:
    msg = exc.msg.lower()
    before = text[:exc.pos].rstrip()
    if "expecting property name" in msg and before.endswith(","):
        return "Remove the trailing comma before the closing bracket or brace."
    if "expecting value" in msg and before.endswith(","):
        return "Remove the trailing comma before the closing bracket or brace."
    if "property name enclosed in double quotes" in msg or text[exc.pos:exc.pos + 1] == "'":
        return "JSON needs double quotes (\") around keys and strings, not single quotes."
    if text[exc.pos:exc.pos + 2] in ("//", "/*") or "#" == text[exc.pos:exc.pos + 1]:
        return "JSON does not allow comments; remove them."
    if "expecting ',' delimiter" in msg:
        return "A comma is missing between two items or properties."
    if "unterminated string" in msg or "invalid control character" in msg:
        return "A string is not closed: add the missing double quote, or escape line breaks as \\n."
    if "extra data" in msg:
        return "There is extra content after the document: a file holds one JSON object."
    return "Fix the JSON syntax at this position, or use Fix with AI."


def _parse(text: str) -> Tuple[Any, List[Dict[str, Any]]]:
    try:
        return json.loads(text), []
    except json.JSONDecodeError as exc:
        line = text.splitlines()[exc.lineno - 1] if text.splitlines() and exc.lineno - 1 < len(text.splitlines()) else ""
        return None, [_issue("error", "invalid_json", f"line {exc.lineno}, column {exc.colno}",
                             f"The file is not valid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno}).",
                             "valid JSON", line.strip(), _syntax_hint(text, exc))]


# --------------------------------------------------------------------------- pass 2: the schema
def _type_fix(expected: Any, found: Any) -> str:
    exp = expected if isinstance(expected, list) else [expected]
    if "array" in exp and isinstance(found, (str, dict)):
        return "Wrap the value in square brackets to make it a list: [ ... ]."
    if "string" in exp and isinstance(found, list):
        return "Use a single text value, or join the items into one string."
    if "string" in exp and isinstance(found, (int, float)) and not isinstance(found, bool):
        return "Put the value in double quotes to make it text."
    if ("number" in exp or "integer" in exp) and isinstance(found, str):
        return "Remove the quotes so the value is a number."
    if "boolean" in exp:
        return "Use true or false, without quotes."
    if "object" in exp:
        return "Use an object: { \"key\": value }."
    return f"Change the value to {' or '.join(map(str, exp))}."


def _schema_issues(doc: Any, schema: Dict[str, Any]) -> List[Dict[str, Any]]:
    try:
        from jsonschema import Draft202012Validator
    except Exception:  # noqa: BLE001
        return []
    try:
        validator = Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(doc), key=lambda e: (list(map(str, e.absolute_path)), e.validator))
    except Exception as exc:  # noqa: BLE001
        return [_issue("error", "schema_invalid", "", f"The template itself could not be applied: {exc}",
                       fix="Ask an administrator to check the process template.")]
    out: List[Dict[str, Any]] = []
    seen = set()
    for e in errors:
        path = _path(e.absolute_path)
        kind = e.validator
        key = (path, kind, str(e.validator_value)[:80])
        if key in seen:
            continue
        seen.add(key)
        if kind == "required":
            have = e.instance if isinstance(e.instance, dict) else {}
            for name in e.validator_value:
                if name not in have:
                    sub = f"{path}.{name}" if path else name
                    out.append(_issue("error", "missing_field", sub, f"'{sub}' is required but missing.",
                                      "present", "missing", f"Add '{name}' to {path or 'the document'}."))
        elif kind == "type":
            out.append(_issue("error", "wrong_type", path,
                              f"'{path or 'document'}' should be {e.validator_value}, not {_type_name(e.instance)}.",
                              e.validator_value, e.instance, _type_fix(e.validator_value, e.instance)))
        elif kind == "enum":
            out.append(_issue("error", "not_allowed", path, f"'{e.instance}' is not an allowed value for '{path}'.",
                              ", ".join(map(str, e.validator_value)), e.instance,
                              "Use one of the allowed values exactly as written."))
        elif kind == "pattern":
            hint = ("Use lower_snake_case: lowercase letters, digits and underscores, starting with a letter or "
                    "digit." if "a-z0-9" in str(e.validator_value) else f"Match the pattern {e.validator_value}.")
            out.append(_issue("error", "bad_format", path, f"'{e.instance}' does not have the expected format.",
                              e.validator_value, e.instance, hint))
        elif kind in ("minItems", "minLength"):
            out.append(_issue("error", "too_short", path, f"'{path}' is too short.",
                              f"at least {e.validator_value} {'item(s)' if kind == 'minItems' else 'character(s)'}",
                              e.instance, "Add the missing content."))
        elif kind == "additionalProperties":
            extra = [k for k in (e.instance or {}) if k not in (e.schema.get("properties") or {})]
            for name in extra:
                sub = f"{path}.{name}" if path else name
                out.append(_issue("error", "unknown_field", sub, f"'{name}' is not allowed here.",
                                  ", ".join((e.schema.get("properties") or {}).keys()), name,
                                  "Remove it or move it to the right section."))
        else:
            out.append(_issue("error", f"schema_{kind}", path, e.message, e.validator_value, e.instance,
                              "Change the value so it matches the template."))
    return out


def _described_props(schema: Dict[str, Any], value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(schema, dict):
        return None
    if isinstance(value, dict) and isinstance(schema.get("properties"), dict):
        return schema["properties"]
    return None


def _unknown_fields(doc: Any, schema: Dict[str, Any], path: str = "") -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(schema, dict):
        return out
    if isinstance(doc, dict):
        props = schema.get("properties")
        if not isinstance(props, dict) or schema.get("additionalProperties") is False:
            # Without properties nothing is described; additionalProperties:false is reported by pass 2.
            if isinstance(props, dict):
                for k, v in doc.items():
                    if k in props:
                        out.extend(_unknown_fields(v, props[k], f"{path}.{k}" if path else k))
            return out
        for k, v in doc.items():
            sub = f"{path}.{k}" if path else k
            if k not in props:
                out.append(_issue("warning", "unknown_field", sub, f"'{sub}' is not described by the template "
                                  "and will be ignored.", ", ".join(props.keys())[:_TRUNC], k,
                                  "Check the spelling, or remove the field."))
            else:
                out.extend(_unknown_fields(v, props[k], sub))
    elif isinstance(doc, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(doc):
            out.extend(_unknown_fields(item, schema["items"], f"{path}[{i}]"))
    return out


# --------------------------------------------------------------------------- pass 3: meaning
def _ids(items: Any) -> List[Tuple[int, Any]]:
    return [(i, it.get("id")) for i, it in enumerate(items or []) if isinstance(it, dict)]


def _find_cycle(graph: Dict[str, List[str]]) -> Optional[List[str]]:
    WHITE, GREY, BLACK = 0, 1, 2
    color = {n: WHITE for n in graph}
    stack: List[str] = []

    def visit(n: str) -> Optional[List[str]]:
        color[n] = GREY
        stack.append(n)
        for m in graph.get(n, []):
            if m not in color:
                continue
            if color[m] == GREY:
                return stack[stack.index(m):] + [m]
            if color[m] == WHITE:
                found = visit(m)
                if found:
                    return found
        stack.pop()
        color[n] = BLACK
        return None

    for node in list(graph):
        if color[node] == WHITE:
            found = visit(node)
            if found:
                return found
    return None


def _list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _semantic_issues(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    stages = [s for s in _list(doc.get("stages")) if isinstance(s, dict)]
    stage_ids = {s.get("id") for s in stages if s.get("id")}
    actor_ids = {a.get("id") for a in _list(doc.get("actors")) if isinstance(a, dict) and a.get("id")}
    controls = levels.leveled_with_paths(doc.get("controls"), "controls")
    kpis = levels.leveled_with_paths(doc.get("kpis"), "kpis")
    control_ids = {c.get("id") for _, c in controls if c.get("id")}

    # duplicate ids per section (controls: across both levels)
    for section in ("stages", "actors", "exceptions", "risks", "regulations", "triggers"):
        seen: Dict[Any, int] = {}
        for i, ident in _ids(doc.get(section) if isinstance(doc.get(section), list) else []):
            if not ident:
                continue
            if ident in seen:
                out.append(_issue("error", "duplicate_id", f"{section}[{i}].id",
                                  f"The id '{ident}' is used twice in {section}.", "a unique id", ident,
                                  f"Rename one of them; ids in {section} must be unique."))
            seen[ident] = i
    seen_c: Dict[Any, str] = {}
    for path, c in controls:
        ident = c.get("id")
        if not ident:
            continue
        if ident in seen_c:
            out.append(_issue("error", "duplicate_id", f"{path}.id", f"The control id '{ident}' is used twice "
                              f"(also at {seen_c[ident]}).", "a unique id", ident,
                              "Rename one of them; control ids must be unique across both levels."))
        else:
            seen_c[ident] = path

    # stages
    graph: Dict[str, List[str]] = {}
    for i, s in enumerate(stages):
        sid = s.get("id")
        deps = [d for d in _list(s.get("depends_on")) if isinstance(d, str)]
        if sid:
            graph[sid] = deps
        for j, d in enumerate(deps):
            if d == sid:
                out.append(_issue("error", "self_dependency", f"stages[{i}].depends_on[{j}]",
                                  f"Stage '{sid}' depends on itself.", "another stage id", d,
                                  "Remove the stage from its own depends_on."))
            elif d not in stage_ids:
                out.append(_issue("error", "unknown_stage", f"stages[{i}].depends_on[{j}]",
                                  f"Stage '{sid}' depends on '{d}', which is not a stage.", sorted(stage_ids), d,
                                  "Use the id of an existing stage, or add that stage."))
        for j, cid in enumerate(_list(s.get("controls"))):
            if cid not in control_ids:
                out.append(_issue("error", "unknown_control", f"stages[{i}].controls[{j}]",
                                  f"Stage '{sid}' applies control '{cid}', which is not defined.",
                                  sorted(control_ids), cid, "Define the control in 'controls' or remove the reference."))
        actor = s.get("actor")
        if actor and actor_ids and actor not in actor_ids:
            out.append(_issue("warning", "unknown_actor", f"stages[{i}].actor",
                              f"Stage '{sid}' names actor '{actor}', which is not in 'actors'.", sorted(actor_ids),
                              actor, "Add the actor to 'actors' or use an existing actor id."))
        decision = s.get("decision") if isinstance(s.get("decision"), dict) else {}
        for j, o in enumerate(_list(decision.get("outcomes"))):
            if not isinstance(o, dict):
                continue
            nxt = o.get("next_stage")
            if nxt and nxt not in stage_ids:
                out.append(_issue("error", "unknown_stage", f"stages[{i}].decision.outcomes[{j}].next_stage",
                                  f"Outcome '{o.get('label')}' of stage '{sid}' goes to '{nxt}', which is not a stage.",
                                  sorted(stage_ids), nxt, "Use the id of an existing stage, or add that stage."))
    cycle = _find_cycle(graph)
    if cycle:
        out.append(_issue("error", "dependency_cycle", "stages",
                          f"The stages depend on each other in a loop: {' → '.join(cycle)}.", "no cycles",
                          " → ".join(cycle), "Remove one of the depends_on links in the loop."))

    # applies_to in every section
    def check_applies(entries: List[Tuple[str, Dict[str, Any]]], what: str) -> None:
        for path, item in entries:
            for j, sid in enumerate(_list(item.get("applies_to"))):
                if sid not in stage_ids:
                    out.append(_issue("error", "unknown_stage", f"{path}.applies_to[{j}]",
                                      f"{what} '{item.get('id') or item.get('name')}' applies to '{sid}', which is "
                                      "not a stage.", sorted(stage_ids), sid,
                                      "Use the id of an existing stage, or remove it."))

    check_applies(controls, "Control")
    check_applies(kpis, "KPI")
    for section, what in (("exceptions", "Exception"), ("risks", "Risk")):
        check_applies([(f"{section}[{i}]", it) for i, it in enumerate(_list(doc.get(section)))
                       if isinstance(it, dict)], what)

    # mandatory controls applied nowhere
    applied = {cid for s in stages for cid in _list(s.get("controls"))}
    for path, c in controls:
        if c.get("mandatory") and c.get("id") and not _list(c.get("applies_to")) and c["id"] not in applied:
            out.append(_issue("warning", "control_unapplied", path,
                              f"Mandatory control '{c['id']}' is not applied to any stage.", "at least one stage",
                              "none", "List the stages it applies to in 'applies_to' or in each stage's 'controls'."))

    proc = doc.get("process") if isinstance(doc.get("process"), dict) else {}
    if proc.get("level") == "subprocess" and not proc.get("parent_process"):
        out.append(_issue("warning", "missing_parent", "process.parent_process",
                          "A subprocess should name its parent process.", "the parent process id", "missing",
                          "Add process.parent_process."))
    out.extend(_v2_issues(doc, stages))
    return out


def _v2_issues(doc: Dict[str, Any], stages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    integ = doc.get("integrations") if isinstance(doc.get("integrations"), dict) else {}
    systems = {x.get("id") for x in _list(integ.get("systems")) if isinstance(x, dict) and x.get("id")}
    services = {x.get("id") for x in _list(integ.get("third_party_services")) if isinstance(x, dict) and x.get("id")}
    connectors = [x for x in _list(integ.get("connectors")) if isinstance(x, dict)]
    declared = systems | services | {c.get("id") for c in connectors if c.get("id")}
    for i, s in enumerate(stages):
        for j, used in enumerate(_list(s.get("uses"))):
            if used not in declared:
                out.append(_issue("warning", "unknown_integration", f"stages[{i}].uses[{j}]",
                                  f"Stage '{s.get('id')}' uses '{used}', which is not declared in 'integrations'.",
                                  sorted(declared), used, "Declare it under integrations, or fix the id."))
    for i, c in enumerate(connectors):
        target = c.get("target")
        if target and (systems or services) and target not in systems | services:
            out.append(_issue("warning", "unknown_connector_target", f"integrations.connectors[{i}].target",
                              f"Connector '{c.get('id')}' targets '{target}', which is not a declared system or "
                              "service.", sorted(systems | services), target,
                              "Declare the system, or point the connector at an existing one."))
    gov = doc.get("governance") if isinstance(doc.get("governance"), dict) else {}
    oversight = gov.get("human_oversight") if isinstance(gov.get("human_oversight"), dict) else {}
    model = oversight.get("model")
    if model in ("human_in_the_loop", "human_on_the_loop") and stages and \
            not any(s.get("actor_type") == "human" or s.get("is_oversight_point") for s in stages):
        out.append(_issue("warning", "oversight_without_human_stage", "governance.human_oversight.model",
                          f"Oversight is '{model}' but no stage is performed by a human or marked as an oversight "
                          "point.", "a human stage", "none", "Add a review stage, or mark one with "
                          "is_oversight_point: true."))
    if gov.get("action_authority") in _COSTLY_AUTHORITY and gov.get("reversibility") in _COSTLY_REVERSIBILITY \
            and model in _NO_OVERSIGHT:
        out.append(_issue("warning", "unguarded_costly_action", "governance",
                          f"The process can {gov.get('action_authority')} with {gov.get('reversibility')} impact "
                          "and has no human oversight.", "human oversight", model or "none",
                          "Set governance.human_oversight, or lower the action authority."))
    ev = doc.get("evidence") if isinstance(doc.get("evidence"), dict) else {}
    if ev.get("confidence") == "high" and "market" in str(ev.get("type") or "").lower():
        out.append(_issue("warning", "overconfident_evidence", "evidence.confidence",
                          "Market research is rated as high-confidence evidence.", "medium or low", "high",
                          "Rate market research as medium unless it is backed by your own data."))
    return out


# --------------------------------------------------------------------------- pass 4: placement
def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _placement_issues(doc: Dict[str, Any], concept_id: Optional[str]) -> List[Dict[str, Any]]:
    if not concept_id:
        return []
    from app.catalog import store as cstore

    out: List[Dict[str, Any]] = []
    concept = cstore.get_concept(concept_id)
    if concept is None:
        return [_issue("error", "unknown_process", "", f"'{concept_id}' is not a process in the catalogue.",
                       "an existing process", concept_id, "Pick the process from the tree, or add it first.")]
    proc = doc.get("process") if isinstance(doc.get("process"), dict) else {}
    if concept["scheme_id"] == "process":
        want = cstore.level_name("process", concept.get("level") or 0)
        if proc.get("level") and proc.get("level") != want:
            out.append(_issue("error", "wrong_level", "process.level",
                              f"The document is a {proc.get('level')} but '{concept['label']}' is a {want}.", want,
                              proc.get("level"), f"Set process.level to \"{want}\", or file it under another node."))
    if proc.get("name") and _norm(proc["name"]) != _norm(concept["label"]) and \
            _norm(concept["label"]) not in _norm(proc["name"]) and _norm(proc["name"]) not in _norm(concept["label"]):
        out.append(_issue("warning", "name_mismatch", "process.name",
                          f"The document is called '{proc['name']}' but is filed under '{concept['label']}'.",
                          concept["label"], proc["name"], "Rename the document, or file it under the right node."))
    cls = doc.get("classification") if isinstance(doc.get("classification"), dict) else {}
    try:
        dom = cstore.domain_of(concept_id) if concept["scheme_id"] == "process" else concept_id
        chain = [cstore.get_concept(c) for c in (cstore.ancestors(dom) if dom else [])]
        labels = {_norm(c["label"]) for c in chain if c}
    except Exception:  # noqa: BLE001
        labels = set()
    if labels:
        for key in ("industry", "domain", "subdomain"):
            val = cls.get(key)
            if val and _norm(val) not in labels:
                out.append(_issue("warning", "classification_mismatch", f"classification.{key}",
                                  f"classification.{key} '{val}' does not match where the document is filed.",
                                  sorted(labels), val, "Correct the classification, or file it elsewhere."))
    return out


# --------------------------------------------------------------------------- entry points
def _stats(doc: Dict[str, Any]) -> Dict[str, int]:
    controls = levels.leveled(doc.get("controls"), "controls")
    kpis = levels.leveled(doc.get("kpis"), "kpis")

    def n(key: str) -> int:
        return len(_list(doc.get(key)))

    return {"stages": n("stages"), "controls": len(controls),
            "mandatory_controls": sum(1 for c in controls if c.get("mandatory")),
            "business_controls": sum(1 for c in controls if c.get("level") == levels.BUSINESS),
            "technical_controls": sum(1 for c in controls if c.get("level") == levels.TECHNICAL),
            "risks": n("risks"), "regulations": n("regulations"), "exceptions": n("exceptions"),
            "actors": n("actors"), "kpis": len(kpis),
            "business_kpis": sum(1 for k in kpis if k.get("level") == levels.BUSINESS),
            "technical_kpis": sum(1 for k in kpis if k.get("level") == levels.TECHNICAL)}


def validate(raw: Any, template: Optional[Dict[str, Any]] = None, concept_id: Optional[str] = None,
             max_kb: Optional[int] = None, classification: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    issues: List[Dict[str, Any]] = []
    doc: Any = None
    tpl = template or {}
    try:
        if max_kb is None:
            from app.config import settings

            max_kb = int(getattr(settings, "PROCESS_DOC_MAX_KB", 512) or 512)
        if isinstance(raw, (dict, list)):
            doc = raw
        else:
            text, problems = _decode(raw, max_kb)
            issues.extend(problems)
            if text is not None:
                doc, problems = _parse(text)
                issues.extend(problems)
        if doc is not None and not isinstance(doc, dict):
            issues.append(_issue("error", "wrong_type", "", "A process document must be a JSON object.", "object",
                                 _type_name(doc), "Wrap the content in { ... }."))
            doc = None
        if isinstance(doc, dict):
            schema = tpl.get("schema") or {}
            if not schema:
                from app.process.templates import DEFAULT_SCHEMA

                schema = DEFAULT_SCHEMA
            issues.extend(_schema_issues(doc, schema))
            issues.extend(_unknown_fields(doc, schema))
            issues.extend(_semantic_issues(doc))
            issues.extend(_placement_issues(doc, concept_id))
    except Exception as exc:  # noqa: BLE001 - never raises
        logger.warning("Process document validation failed: %s", exc)
        issues.append(_issue("error", "validation_failed", "", f"The document could not be checked: {exc}"))
    issues = issues[:_MAX_ISSUES]
    errors = [i for i in issues if i["severity"] == "error"]
    warnings = [i for i in issues if i["severity"] != "error"]
    if errors:
        summary = f"{len(errors)} error(s) must be fixed" + (f", {len(warnings)} warning(s)." if warnings else ".")
    else:
        summary = "Matches the template" + (f" — {len(warnings)} warning(s)." if warnings else ".")
    report: Dict[str, Any] = {
        "valid": not errors, "errors": errors, "warnings": warnings, "issues": issues, "summary": summary,
        "document": doc if isinstance(doc, dict) else None,
        "template": {"id": tpl.get("id"), "name": tpl.get("name"), "version": tpl.get("version"),
                     "concept_id": tpl.get("concept_id"), "scope_path": tpl.get("scope_path"),
                     "inherited": tpl.get("inherited", False)},
        "stats": _stats(doc) if isinstance(doc, dict) else {},
    }
    if classification:
        report["classification"] = classification
    return report


def public_report(report: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in (report or {}).items() if k != "document"}
