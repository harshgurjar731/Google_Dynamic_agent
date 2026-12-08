"""The edit-operation vocabulary revisions are expressed in, applied deterministically.

A model never returns a whole definition: it names what to change, and this module does
the rewiring the same way every time (predecessors and successors, parallel groups,
branches, the entry step, renamed output variables). ``normalise`` restores the
planned-workflow invariants; ``dangling_references`` reports templates that still read a
removed step's output.

Operation shapes (``op`` plus arguments):

- ``{"op": "add_step", "step": {id, type, description?, tier?, config?, parallel_group?},
  "after"?: id, "before"?: id, "branch"?: "true"|"false"}`` (``branch`` with ``after`` = a condition)
- ``{"op": "remove_step", "step_id"}``
- ``{"op": "update_step", "step_id", "changes": {description?, tier?, type?, config?, replace_config?}}``
  (a config value of null deletes that key; ``replace_config: true`` replaces the config wholesale)
- ``{"op": "rename_step", "step_id", "new_id"}``
- ``{"op": "move_step", "step_id", "after"?: id, "before"?: id, "branch"?}``
- ``{"op": "set_next_steps", "step_id", "next_steps": [ids]}``
- ``{"op": "set_parallel_group", "step_ids": [ids], "group": name|null}``
- ``{"op": "set_entry_step", "step_id"}``
- ``{"op": "update_workflow", "description"?}``
- ``{"op": "upsert_input", "input": {name, type?, description?, required?, ...}}``
- ``{"op": "remove_input", "name"}``
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

STEP_TYPES = ("agent", "tool", "connector", "condition", "transform")
_ALL_STEP_TYPES = STEP_TYPES + ("human_review",)
_STEP_ID_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
_BRANCH_KEYS = {"true": "true_step", "false": "false_step"}
OPERATION_TYPES = ("add_step", "remove_step", "update_step", "rename_step", "move_step", "set_next_steps",
                   "set_parallel_group", "set_entry_step", "update_workflow", "upsert_input", "remove_input")
_REQUIRED_ARGS = {
    "add_step": ("step",), "remove_step": ("step_id",), "update_step": ("step_id", "changes"),
    "rename_step": ("step_id", "new_id"), "move_step": ("step_id",), "set_next_steps": ("step_id", "next_steps"),
    "set_parallel_group": ("step_ids",), "set_entry_step": ("step_id",), "update_workflow": (),
    "upsert_input": ("input",), "remove_input": ("name",),
}


class OperationError(ValueError):
    """One operation could not be applied."""


@dataclass
class ApplyResult:
    definition: Dict[str, Any]
    outcomes: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def applied(self) -> List[Dict[str, Any]]:
        return [o for o in self.outcomes if o.get("ok")]

    @property
    def failed(self) -> List[Dict[str, Any]]:
        return [o for o in self.outcomes if not o.get("ok")]


def slug_step_id(raw: Any) -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", str(raw or "")).strip("_").lower()
    if not s:
        s = "step"
    if not re.match(r"^[A-Za-z_]", s):
        s = "s_" + s
    return s[:64]


def output_variable(step_id: str) -> str:
    return f"step_{step_id}_output"


def is_valid_step_id(step_id: Any) -> bool:
    return isinstance(step_id, str) and bool(_STEP_ID_RE.match(step_id))


def _kind(step: Dict[str, Any]) -> str:
    t = step.get("type")
    return getattr(t, "value", t) or ""


class _Graph:
    def __init__(self, definition: Dict[str, Any]) -> None:
        self.d = definition
        self.d.setdefault("steps", [])

    @property
    def steps(self) -> List[Dict[str, Any]]:
        return self.d["steps"]

    def ids(self) -> List[str]:
        return [s["id"] for s in self.steps]

    def has(self, step_id: str) -> bool:
        return any(s["id"] == step_id for s in self.steps)

    def get(self, step_id: str) -> Dict[str, Any]:
        for s in self.steps:
            if s["id"] == step_id:
                return s
        raise OperationError(f"There is no step '{step_id}'.")

    def group(self, step: Dict[str, Any]) -> List[Dict[str, Any]]:
        g = step.get("parallel_group")
        if not g:
            return [step]
        return [s for s in self.steps if s.get("parallel_group") == g]

    def successors(self, step: Dict[str, Any]) -> List[str]:
        out = list(step.get("next_steps") or [])
        cfg = step.get("config") or {}
        for key in _BRANCH_KEYS.values():
            if cfg.get(key):
                out.append(cfg[key])
        return list(dict.fromkeys(out))

    def predecessors(self, step_id: str) -> List[Dict[str, Any]]:
        return [s for s in self.steps if step_id in self.successors(s)]

    def redirect(self, source: Dict[str, Any], old: str, new: Optional[str]) -> None:
        nxt = []
        for t in source.get("next_steps") or []:
            t = new if t == old else t
            if t and t not in nxt and t != source["id"]:
                nxt.append(t)
        source["next_steps"] = nxt
        cfg = source.get("config") or {}
        for key in _BRANCH_KEYS.values():
            if cfg.get(key) == old:
                if new:
                    cfg[key] = new
                else:
                    cfg.pop(key, None)

    def set_next(self, step: Dict[str, Any], targets: List[str]) -> None:
        for member in self.group(step):
            member["next_steps"] = [t for t in targets if t != member["id"]]


# --------------------------------------------------------------------------- handlers
def _new_step(raw: Dict[str, Any], graph: _Graph) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise OperationError("add_step needs a 'step' object.")
    step_id = raw.get("id") or slug_step_id(raw.get("description") or raw.get("type"))
    if not is_valid_step_id(step_id):
        raise OperationError(f"'{step_id}' is not a valid step id (letters, digits and underscores).")
    if graph.has(step_id):
        raise OperationError(f"A step named '{step_id}' already exists.")
    stype = raw.get("type")
    if stype not in _ALL_STEP_TYPES:
        raise OperationError(f"Unknown step type '{stype}'. Use one of: {', '.join(STEP_TYPES)}.")
    step = {"id": step_id, "type": stype, "config": dict(raw.get("config") or {}), "next_steps": []}
    for key in ("description", "tier", "parallel_group"):
        if raw.get(key):
            step[key] = raw[key]
    return step


def _attach(graph: _Graph, step: Dict[str, Any], op: Dict[str, Any]) -> None:
    after, before, branch = op.get("after"), op.get("before"), op.get("branch")
    if after:
        anchor = graph.get(after)
        if branch:
            key = _BRANCH_KEYS.get(str(branch).lower())
            if key is None or _kind(anchor) != "condition":
                raise OperationError(f"'{after}' is not a condition, so it has no '{branch}' branch.")
            cfg = anchor.setdefault("config", {})
            old = cfg.get(key)
            cfg[key] = step["id"]
            step["next_steps"] = [old] if old else []
            return
        old_next = list(anchor.get("next_steps") or [])
        step["next_steps"] = [t for t in old_next if t != step["id"]]
        graph.set_next(anchor, [step["id"]])
        return
    if before:
        target = graph.get(before)
        for pred in graph.predecessors(before):
            if pred["id"] != step["id"]:
                graph.redirect(pred, before, step["id"])
        step["next_steps"] = [target["id"]]
        if graph.d.get("entry_step") == before:
            graph.d["entry_step"] = step["id"]
        return
    # unconnected


def _op_add_step(graph: _Graph, op: Dict[str, Any]) -> str:
    step = _new_step(op.get("step"), graph)
    graph.steps.append(step)
    _attach(graph, step, op)
    if not graph.d.get("entry_step"):
        graph.d["entry_step"] = step["id"]
    return f"Added step '{step['id']}'"


def _detach(graph: _Graph, step: Dict[str, Any]) -> None:
    sid = step["id"]
    siblings = [s for s in graph.group(step) if s["id"] != sid] if step.get("parallel_group") else []
    successors = [t for t in graph.successors(step) if t != sid]
    for pred in graph.predecessors(sid):
        if pred["id"] == sid:
            continue
        replacement = siblings[0]["id"] if siblings else (successors[0] if successors else None)
        graph.redirect(pred, sid, replacement)
        if replacement is None:
            continue
        if not siblings and len(successors) > 1 and _kind(pred) != "condition":
            extra = [t for t in successors[1:] if t not in pred["next_steps"]]
            pred["next_steps"] = list(pred["next_steps"]) + extra
    if graph.d.get("entry_step") == sid:
        graph.d["entry_step"] = siblings[0]["id"] if siblings else (successors[0] if successors else None)
    step["next_steps"] = []
    if siblings and len(siblings) == 1:
        siblings[0].pop("parallel_group", None)
    step.pop("parallel_group", None)


def _op_remove_step(graph: _Graph, op: Dict[str, Any]) -> str:
    step = graph.get(op["step_id"])
    if len(graph.steps) <= 1:
        raise OperationError("A workflow needs at least one step.")
    _detach(graph, step)
    graph.d["steps"] = [s for s in graph.steps if s["id"] != step["id"]]
    (graph.d.get("ui_layout") or {}).pop(step["id"], None)
    return f"Removed step '{step['id']}'"


def _op_update_step(graph: _Graph, op: Dict[str, Any]) -> str:
    step = graph.get(op["step_id"])
    changes = op.get("changes") or {}
    if not isinstance(changes, dict):
        raise OperationError("update_step needs a 'changes' object.")
    for key in ("description", "tier"):
        if key in changes:
            if changes[key] is None:
                step.pop(key, None)
            else:
                step[key] = changes[key]
    if "type" in changes and changes["type"]:
        if changes["type"] not in _ALL_STEP_TYPES:
            raise OperationError(f"Unknown step type '{changes['type']}'.")
        step["type"] = changes["type"]
    if "config" in changes and changes["config"] is not None:
        if not isinstance(changes["config"], dict):
            raise OperationError("'config' must be an object.")
        if changes.get("replace_config"):
            step["config"] = dict(changes["config"])
        else:
            cfg = step.setdefault("config", {})
            for k, v in changes["config"].items():
                if v is None:
                    cfg.pop(k, None)
                else:
                    cfg[k] = v
    return f"Updated step '{step['id']}'"


def _replace_refs(value: Any, old: str, new: str) -> Any:
    if isinstance(value, str):
        return re.sub(rf"\b{re.escape(output_variable(old))}\b", output_variable(new), value)
    if isinstance(value, dict):
        return {k: _replace_refs(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace_refs(v, old, new) for v in value]
    return value


def _op_rename_step(graph: _Graph, op: Dict[str, Any]) -> str:
    old, new = op["step_id"], op["new_id"]
    step = graph.get(old)
    if not is_valid_step_id(new):
        raise OperationError(f"'{new}' is not a valid step id (letters, digits and underscores).")
    if graph.has(new):
        raise OperationError(f"A step named '{new}' already exists.")
    for s in graph.steps:
        graph.redirect(s, old, new)
        s["config"] = _replace_refs(s.get("config") or {}, old, new)
        cfg = s["config"]
        if cfg.get("review_of") == old:
            cfg["review_of"] = new
    step["id"] = new
    if graph.d.get("entry_step") == old:
        graph.d["entry_step"] = new
    layout = graph.d.get("ui_layout") or {}
    if old in layout:
        layout[new] = layout.pop(old)
    return f"Renamed step '{old}' to '{new}'"


def _op_move_step(graph: _Graph, op: Dict[str, Any]) -> str:
    step = graph.get(op["step_id"])
    if not (op.get("after") or op.get("before")):
        raise OperationError("move_step needs 'after' or 'before'.")
    if step["id"] in (op.get("after"), op.get("before")):
        raise OperationError("A step cannot be moved next to itself.")
    _detach(graph, step)
    _attach(graph, step, op)
    return f"Moved step '{step['id']}'"


def _op_set_next_steps(graph: _Graph, op: Dict[str, Any]) -> str:
    step = graph.get(op["step_id"])
    targets = list(op.get("next_steps") or [])
    for t in targets:
        graph.get(t)
    step["next_steps"] = [t for t in dict.fromkeys(targets) if t != step["id"]]
    return f"Set the next steps of '{step['id']}'"


def _op_set_parallel_group(graph: _Graph, op: Dict[str, Any]) -> str:
    ids = list(dict.fromkeys(op.get("step_ids") or []))
    members = [graph.get(i) for i in ids]
    group = op.get("group")
    if not group:
        for m in members:
            m.pop("parallel_group", None)
        return "Dissolved the parallel group"
    if len(members) < 2:
        raise OperationError("A parallel group needs at least 2 steps.")
    if any(_kind(m) == "condition" for m in members):
        raise OperationError("A condition cannot be in a parallel group.")
    member_ids = set(ids)
    continuation = None
    for m in members:
        for t in graph.successors(m):
            if t not in member_ids:
                continuation = t
                break
        if continuation:
            break
    for m in members:
        m["parallel_group"] = group
        m["next_steps"] = [continuation] if continuation else []
    first = members[0]["id"]
    for s in graph.steps:
        if s["id"] in member_ids:
            continue
        for mid in ids[1:]:
            if mid in graph.successors(s):
                graph.redirect(s, mid, first)
    if graph.d.get("entry_step") in member_ids:
        graph.d["entry_step"] = first
    return f"Grouped {', '.join(ids)} to run in parallel"


def _op_set_entry_step(graph: _Graph, op: Dict[str, Any]) -> str:
    graph.get(op["step_id"])
    graph.d["entry_step"] = op["step_id"]
    return f"The workflow now starts at '{op['step_id']}'"


def _op_update_workflow(graph: _Graph, op: Dict[str, Any]) -> str:
    if "description" in op:
        graph.d["description"] = op.get("description") or ""
    return "Updated the workflow"


def _op_upsert_input(graph: _Graph, op: Dict[str, Any]) -> str:
    field_ = dict(op.get("input") or {})
    name = field_.get("name")
    if not name or not is_valid_step_id(name):
        raise OperationError("An input needs a valid name.")
    field_.setdefault("type", "string")
    inputs = graph.d.setdefault("input_schema", [])
    for i, f in enumerate(inputs):
        if f.get("name") == name:
            inputs[i] = {**f, **field_}
            return f"Updated input '{name}'"
    inputs.append(field_)
    return f"Added input '{name}'"


def _op_remove_input(graph: _Graph, op: Dict[str, Any]) -> str:
    name = op["name"]
    inputs = graph.d.get("input_schema") or []
    kept = [f for f in inputs if f.get("name") != name]
    if len(kept) == len(inputs):
        raise OperationError(f"There is no input '{name}'.")
    graph.d["input_schema"] = kept
    return f"Removed input '{name}'"


_HANDLERS: Dict[str, Callable[[_Graph, Dict[str, Any]], str]] = {
    "add_step": _op_add_step, "remove_step": _op_remove_step, "update_step": _op_update_step,
    "rename_step": _op_rename_step, "move_step": _op_move_step, "set_next_steps": _op_set_next_steps,
    "set_parallel_group": _op_set_parallel_group, "set_entry_step": _op_set_entry_step,
    "update_workflow": _op_update_workflow, "upsert_input": _op_upsert_input, "remove_input": _op_remove_input,
}


# --------------------------------------------------------------------------- repair
def normalise(definition: Dict[str, Any]) -> List[str]:
    graph = _Graph(definition)
    notes: List[str] = []
    ids = set(graph.ids())
    for s in graph.steps:
        before = list(s.get("next_steps") or [])
        s["next_steps"] = [t for t in dict.fromkeys(before) if t in ids and t != s["id"]]
        if s["next_steps"] != before:
            notes.append(f"{s['id']}: dropped links to missing steps")
        cfg = s.get("config") or {}
        for key in _BRANCH_KEYS.values():
            if cfg.get(key) and cfg[key] not in ids:
                notes.append(f"{s['id']}: cleared dangling {key}")
                cfg.pop(key, None)
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for s in graph.steps:
        if s.get("parallel_group"):
            groups.setdefault(s["parallel_group"], []).append(s)
    for name, members in groups.items():
        if len(members) == 1:
            members[0].pop("parallel_group", None)
            notes.append(f"{members[0]['id']}: dissolved single-member group {name}")
            continue
        longest = max((m.get("next_steps") or [] for m in members), key=len)
        for m in members:
            if (m.get("next_steps") or []) != longest:
                notes.append(f"{m['id']}: {m.get('next_steps') or []} -> {longest} (group {name})")
                m["next_steps"] = list(longest)
    entry = definition.get("entry_step")
    if entry not in ids and graph.steps:
        targeted = {t for s in graph.steps for t in graph.successors(s)}
        roots = [s["id"] for s in graph.steps if s["id"] not in targeted]
        definition["entry_step"] = roots[0] if roots else graph.steps[0]["id"]
        notes.append(f"entry step set to '{definition['entry_step']}'")
    layout = definition.get("ui_layout")
    if isinstance(layout, dict):
        for k in [k for k in layout if k not in ids]:
            layout.pop(k, None)
    return notes


def dangling_references(definition: Dict[str, Any]) -> List[Dict[str, Any]]:
    ids = {s.get("id") for s in definition.get("steps") or []}
    out: List[Dict[str, Any]] = []
    pattern = re.compile(r"step_([A-Za-z0-9_]+?)_output\b")
    for s in definition.get("steps") or []:
        text = json.dumps(s.get("config") or {}, default=str)
        missing = sorted({m for m in pattern.findall(text) if m not in ids})
        for m in missing:
            out.append({"step_id": s.get("id"), "missing_step": m,
                        "message": f"Step '{s.get('id')}' still reads {output_variable(m)}, but step '{m}' no "
                                   f"longer exists."})
    return out


def validate_operation_shape(op: Any) -> Optional[str]:
    if not isinstance(op, dict):
        return "An operation must be an object."
    kind = op.get("op")
    if kind not in OPERATION_TYPES:
        return f"Unknown operation '{kind}'."
    missing = [a for a in _REQUIRED_ARGS.get(kind, ()) if op.get(a) in (None, "")]
    if missing:
        return f"{kind} needs {', '.join(missing)}."
    return None


def apply_operations(definition: Any, operations: List[Dict[str, Any]], repair: bool = True) -> ApplyResult:
    dump = getattr(definition, "model_dump", None)
    working = dump(mode="json") if callable(dump) else copy.deepcopy(definition or {})
    result = ApplyResult(definition=working)
    for i, op in enumerate(operations or []):
        problem = validate_operation_shape(op)
        if problem:
            result.outcomes.append({"index": i, "op": (op or {}).get("op") if isinstance(op, dict) else None,
                                    "ok": False, "note": problem})
            continue
        snapshot = copy.deepcopy(result.definition)
        try:
            note = _HANDLERS[op["op"]](_Graph(result.definition), op)
            result.outcomes.append({"index": i, "op": op["op"], "ok": True, "note": note})
        except (OperationError, KeyError, TypeError) as exc:
            result.definition = snapshot
            msg = str(exc) if isinstance(exc, OperationError) else f"{type(exc).__name__}: {exc}"
            result.outcomes.append({"index": i, "op": op["op"], "ok": False, "note": msg})
    if repair:
        result.warnings.extend(normalise(result.definition))
        result.warnings.extend(d["message"] for d in dangling_references(result.definition))
    return result
