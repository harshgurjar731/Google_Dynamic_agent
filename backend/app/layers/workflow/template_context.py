"""Deterministic fixes to agent prompt templates after the data-flow decision.

- ``ensure_capability_inputs`` wires every input a capability declares but its template
  never references.
- ``add_value_legend`` appends what each referenced value means, from the contract of the
  step that produces it.

Both are idempotent. Two real failures led here: a credit-risk agent was never handed the
internal credit file, and a policy agent read a 0–100 ``risk_score`` as a credit score.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

_REF = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_STEP_OUT = re.compile(r"^step_(.+)_output$")
LEGEND_MARKER = "What the values above mean (from the contracts of the steps that produce them):"
_LEGEND_BUDGET = 1600
_NOTE_BUDGET = 320
_GENERIC = {"result", "results", "data", "output", "outputs", "detail", "details", "info", "information", "record",
            "records", "value", "values", "the", "of", "and", "from", "step", "response", "summary"}


# --------------------------------------------------------------------------- name matching
def _tokens(name: Any) -> Set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", str(name or "").lower()) if t}


def _matches(a: Any, b: Any) -> bool:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return len(small) >= 2 and small <= big


def _loosely(wanted: Any, step_name: Any) -> bool:
    ta, tb = _tokens(wanted) - _GENERIC, _tokens(step_name) - _GENERIC
    if not ta or not tb:
        return False
    if ta == tb or ta <= tb or tb <= ta:
        return True
    # stems: "affordability" in both
    return bool({a for a in ta for b in tb if len(a) > 4 and (a.startswith(b[:6]) or b.startswith(a[:6]))})


def _snake(text: Any) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", str(text or "").lower())).strip("_")


# --------------------------------------------------------------------------- graph helpers
def _sget(step: Any, key: str) -> Any:
    return step.get(key) if isinstance(step, dict) else getattr(step, key, None)


def _type(step: Any) -> str:
    t = _sget(step, "type")
    return getattr(t, "value", t) or ""


def _config(step: Any) -> Dict[str, Any]:
    cfg = _sget(step, "config")
    if cfg is None:
        cfg = {}
        if isinstance(step, dict):
            step["config"] = cfg
    return cfg


def _refs(template: str) -> List[List[str]]:
    return [m.group(1).strip().split(".") for m in _REF.finditer(template or "")]


def _ancestors(steps: List[Any]) -> Dict[str, Set[str]]:
    parents: Dict[str, Set[str]] = {}
    for s in steps:
        cfg = _config(s)
        for n in list(_sget(s, "next_steps") or []) + [cfg.get("true_step"), cfg.get("false_step")]:
            if n:
                parents.setdefault(n, set()).add(_sget(s, "id"))
    out: Dict[str, Set[str]] = {}
    for s in steps:
        sid = _sget(s, "id")
        seen: Set[str] = set()
        todo = list(parents.get(sid, ()))
        while todo:
            p = todo.pop()
            if p in seen:
                continue
            seen.add(p)
            todo += list(parents.get(p, ()))
        out[sid] = seen
    return out


def _activity(step: Any, activities: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    return activities.get(_config(step).get("tool_name") or "") or {}


def _output_fields(step: Any, cap: Any, activities: Dict[str, Dict[str, Any]]) -> List[str]:
    fields = list(getattr(cap, "outputs", None) or []) if cap is not None else []
    props = ((_activity(step, activities).get("output_schema") or {}).get("properties") or {})
    return list(dict.fromkeys(fields + list(props)))


def _as_map(activities: Any) -> Dict[str, Dict[str, Any]]:
    if isinstance(activities, dict):
        return activities
    return {a.get("name"): a for a in activities or [] if isinstance(a, dict) and a.get("name")}


def _inputs(input_schema: Any) -> List[Dict[str, Any]]:
    if isinstance(input_schema, dict):
        return [{"name": k, **(v if isinstance(v, dict) else {})} for k, v in (input_schema.get("properties") or {}).items()]
    return [i for i in input_schema or [] if isinstance(i, dict) and i.get("name")]


# --------------------------------------------------------------------------- inputs
def _covered(template: str, wanted: str, refs: List[List[str]]) -> bool:
    for parts in refs:
        if any(_matches(wanted, p) for p in parts):
            return True
    return _snake(wanted) in _snake(template)


def _source(wanted: str, step: Any, by_id: Dict[str, Any], ancestors: Set[str], caps: Dict[str, Any],
            activities: Dict[str, Dict[str, Any]], inputs: List[Dict[str, Any]]) -> Tuple[Optional[str], bool]:
    for aid in ancestors:
        anc = by_id.get(aid)
        if anc is None:
            continue
        props = ((_activity(anc, activities).get("output_schema") or {}).get("properties") or {})
        for f in _output_fields(anc, caps.get(aid), activities):
            if _matches(wanted, f):
                return (f"{{{{step_{aid}_output.{f}}}}}" if f in props else f"{{{{step_{aid}_output}}}}"), False
    for aid in ancestors:
        anc = by_id.get(aid)
        cap = caps.get(aid)
        name = (getattr(cap, "name", None) if cap is not None else None) or _sget(anc, "description") or aid
        if anc is not None and _loosely(wanted, name):
            return f"{{{{step_{aid}_output}}}}", False
    for i in inputs:
        if _matches(wanted, i["name"]):
            return f"{{{{{i['name']}}}}}", True
    records = [i for i in inputs if i.get("type") == "object"]
    if len(records) == 1:
        return f"{{{{{records[0]['name']}.{_snake(wanted)}}}}}", True
    return None, False


def ensure_capability_inputs(steps: List[Any], capabilities: Iterable[Any], input_schema: Any = None,
                             activities: Any = None) -> List[Dict[str, Any]]:
    caps = {c.id: c for c in capabilities or [] if getattr(c, "id", None)}
    acts = _as_map(activities)
    inputs = _inputs(input_schema)
    by_id = {_sget(s, "id"): s for s in steps}
    ancestors = _ancestors(steps)
    notes: List[Dict[str, Any]] = []
    for step in steps:
        sid = _sget(step, "id")
        cap = caps.get(sid)
        cfg = _config(step)
        template = cfg.get("query_template")
        if _type(step) != "agent" or cap is None or not template:
            continue
        for wanted in cap.inputs or []:
            if _covered(template, wanted, _refs(template)):
                continue
            src, from_input = _source(wanted, step, by_id, ancestors.get(sid, set()), caps, acts, inputs)
            if src is None:
                notes.append({"severity": "warning", "code": "dataflow.input_unbound", "step_id": sid,
                              "message": f"Step '{sid}' needs '{wanted}' but its prompt did not include it; no "
                                         f"earlier step or run input provides it, so the agent will work without it."})
                continue
            label = str(wanted).replace("_", " ").strip().capitalize()
            block = f"Also provided:\n\n{label}:\n{src}"
            if LEGEND_MARKER in template:
                head, tail = template.split(LEGEND_MARKER, 1)
                template = f"{head.rstrip()}\n\n{block}\n\n{LEGEND_MARKER}{tail}"
            else:
                template = f"{template.rstrip()}\n\n{block}"
            cfg["query_template"] = template
            extra = " from the run input — make sure every run provides it." if from_input else ""
            notes.append({"severity": "warning", "code": "dataflow.input_wired", "step_id": sid,
                          "message": f"Step '{sid}' needs '{wanted}' but its prompt did not include it; wired {src}"
                                     f"{extra}"})
    return notes


# --------------------------------------------------------------------------- legend
def _schema_notes(schema: Any, prefix: str = "", depth: int = 0) -> List[str]:
    out: List[str] = []
    for name, prop in ((schema or {}).get("properties") or {}).items():
        if not isinstance(prop, dict):
            continue
        bits = []
        if prop.get("description"):
            bits.append(str(prop["description"]))
        lo, hi = prop.get("minimum"), prop.get("maximum")
        if lo is not None and hi is not None:
            bits.append(f"range {lo}–{hi}")
        if prop.get("enum"):
            bits.append("one of " + ", ".join(str(v) for v in prop["enum"][:8]))
        if bits:
            out.append(f"- {prefix}{name}: " + "; ".join(bits))
        if depth == 0 and prop.get("type") == "object":
            out += _schema_notes(prop, f"{prefix}{name}.", depth + 1)
    return out


def add_value_legend(steps: List[Any], provisioned_agents: Optional[Dict[str, Any]] = None, activities: Any = None,
                     input_schema: Any = None) -> int:
    acts = _as_map(activities)
    agents = provisioned_agents or {}
    by_id = {_sget(s, "id"): s for s in steps}
    inputs = {i["name"]: i for i in _inputs(input_schema)}
    changed = 0
    for step in steps:
        cfg = _config(step)
        template = cfg.get("query_template")
        if _type(step) != "agent" or not template or LEGEND_MARKER in template:
            continue
        lines: List[str] = []
        heads = list(dict.fromkeys(parts[0] for parts in _refs(template)))
        for head in heads:
            m = _STEP_OUT.match(head)
            if m:
                producer = by_id.get(m.group(1))
                if producer is None:
                    continue
                if _type(producer) == "tool":
                    notes = _schema_notes(_activity(producer, acts).get("output_schema"))
                    if notes:
                        lines.append(f"{head}:")
                        lines += notes
                elif _type(producer) == "agent":
                    pcfg = _config(producer)
                    info = agents.get(m.group(1)) or {}
                    schema = pcfg.get("output_schema") or info.get("output_schema")
                    if schema:
                        notes = _schema_notes(schema)
                        if notes:
                            lines.append(f"{head}:")
                            lines += notes
                    else:
                        detail = pcfg.get("output_contract_detail") or pcfg.get("output_contract") or \
                            info.get("output_contract")
                        if detail:
                            lines.append(f"- {head}: {str(detail)[:_NOTE_BUDGET]}")
            elif head in inputs:
                i = inputs[head]
                if i.get("description"):
                    lines.append(f"- {head}: {i['description']}")
                lines += _schema_notes(i.get("schema") or i, f"{head}.")
        if not lines:
            continue
        legend = "\n".join(lines)[:_LEGEND_BUDGET]
        cfg["query_template"] = f"{template.rstrip()}\n\n{LEGEND_MARKER}\n{legend}"
        changed += 1
    return changed
