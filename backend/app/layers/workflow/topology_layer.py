"""``StepTopologyLayer``: decides the structure of the execution graph — steps, types,
edges, parallel groups and bindings — then repairs fan-outs, divergent parallel groups
and unreachable conditions, so the graph is what the engine actually executes.

Both executors follow only ``next_steps[0]`` outside a group (a workflow once silently
lost three steps that way); an unreachable condition is a business rule that never runs;
a divergent parallel group loses successors because the engine advances from the first
member. Pinning keeps a published workflow running the exact code it was validated with.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS
from app.layers.workflow.base import WorkflowDecisionLayer

logger = logging.getLogger(__name__)

_VALID_TYPES = ("agent", "tool", "connector", "condition", "transform")
BINDING_KEYS = ("agent_id", "tool_name", "connector_id", "connector_name", "true_step", "false_step")


# --------------------------------------------------------------------------- graph helpers
def _g(step: Any, key: str, default: Any = None) -> Any:
    if isinstance(step, dict):
        return step.get(key, default)
    return getattr(step, key, default)


def _set(step: Any, key: str, value: Any) -> None:
    if isinstance(step, dict):
        step[key] = value
    else:
        setattr(step, key, value)


def _cfg(step: Any) -> Dict[str, Any]:
    c = _g(step, "config")
    return c if isinstance(c, dict) else {}


def _type(step: Any) -> str:
    t = _g(step, "type")
    return str(getattr(t, "value", t) or "agent")


def _depends_on(a: str, b: str, deps: Dict[str, Iterable[str]]) -> bool:
    """True when ``a`` depends (transitively) on ``b``."""
    seen: Set[str] = set()
    todo = list(deps.get(a) or [])
    while todo:
        x = todo.pop()
        if x == b:
            return True
        if x in seen:
            continue
        seen.add(x)
        todo.extend(deps.get(x) or [])
    return False


def _dependency_order(ids: List[str], deps: Dict[str, Iterable[str]]) -> List[str]:
    """Stable topological pick: repeatedly the first id none of the rest depend-before."""
    left = list(ids)
    out: List[str] = []
    while left:
        for i, x in enumerate(left):
            if not any(_depends_on(x, y, deps) for y in left if y != x):
                out.append(left.pop(i))
                break
        else:  # cycle: keep the given order
            out.extend(left)
            break
    return out


def _repair_fan_outs(steps: List[Any], deps: Dict[str, Iterable[str]]) -> List[str]:
    changes: List[str] = []
    by_id = {_g(s, "id"): s for s in steps}
    for s in list(steps):
        nxt = [n for n in _g(s, "next_steps") or [] if n in by_id]
        if _type(s) == "condition" or len(nxt) < 2:
            continue
        sid = _g(s, "id")
        groups = {_g(by_id[n], "parallel_group") for n in nxt}
        if len(groups) == 1 and None not in groups:
            _set(s, "next_steps", [nxt[0]])
            changes.append(f"{sid}: {nxt} → {[nxt[0]]} (group {groups.pop()})")
            continue
        independent = not any(_depends_on(a, b, deps) for a in nxt for b in nxt if a != b)
        if independent:
            group = f"{sid}_fanout"
            for n in nxt:
                _set(by_id[n], "parallel_group", group)
            _set(s, "next_steps", [nxt[0]])
            changes.append(f"{sid}: {nxt} → {[nxt[0]]} (group {group})")
            continue
        order = _dependency_order(nxt, deps)
        outside = Counter(o for n in order for o in (_g(by_id[n], "next_steps") or []) if o not in order)
        tail = [outside.most_common(1)[0][0]] if outside else []
        _set(s, "next_steps", [order[0]])
        changes.append(f"{sid}: {nxt} → {[order[0]]} (chained)")
        for a, b in zip(order, order[1:]):
            if _g(by_id[a], "parallel_group"):
                _set(by_id[a], "parallel_group", None)
            before = list(_g(by_id[a], "next_steps") or [])
            _set(by_id[a], "next_steps", [b])
            if before != [b]:
                changes.append(f"{a}: {before} → {[b]} (chained)")
        last = order[-1]
        before = list(_g(by_id[last], "next_steps") or [])
        if before != tail and tail:
            _set(by_id[last], "next_steps", tail)
            changes.append(f"{last}: {before} → {tail} (chained)")
    return changes


def _converge_groups(steps: List[Any]) -> List[str]:
    changes: List[str] = []
    groups: Dict[str, List[Any]] = {}
    for s in steps:
        g = _g(s, "parallel_group")
        if g:
            groups.setdefault(g, []).append(s)
    for g, members in groups.items():
        if len(members) < 2:
            continue
        longest = max((list(_g(m, "next_steps") or []) for m in members), key=len)
        member_ids = {_g(m, "id") for m in members}
        longest = [n for n in longest if n not in member_ids]
        for m in members:
            before = list(_g(m, "next_steps") or [])
            if before != longest:
                _set(m, "next_steps", list(longest))
                changes.append(f"{_g(m, 'id')}: {before} → {longest} (group {g})")
    return changes


def normalise_graph(steps: List[Any], deps: Optional[Dict[str, Iterable[str]]] = None) -> List[str]:
    """Repairs fan-outs and converges parallel groups in place; returns change notes."""
    deps = deps or {}
    changes = _repair_fan_outs(steps, deps)
    changes += _converge_groups(steps)
    return changes


def _reachable(steps: List[Any], entry: Optional[str]) -> Set[str]:
    by_id = {_g(s, "id"): s for s in steps}
    groups: Dict[str, List[str]] = {}
    for s in steps:
        if _g(s, "parallel_group"):
            groups.setdefault(_g(s, "parallel_group"), []).append(_g(s, "id"))
    seen: Set[str] = set()
    todo = [entry] if entry in by_id else []
    while todo:
        sid = todo.pop()
        if sid in seen or sid not in by_id:
            continue
        seen.add(sid)
        s = by_id[sid]
        todo.extend(_g(s, "next_steps") or [])
        cfg = _cfg(s)
        todo.extend(x for x in (cfg.get("true_step"), cfg.get("false_step")) if x)
        g = _g(s, "parallel_group")
        if g:
            todo.extend(groups.get(g, []))
    return seen


def _wire_unreachable_conditions(steps: List[Any], entry: Optional[str],
                                 deps: Dict[str, Iterable[str]]) -> List[str]:
    changes: List[str] = []
    by_id = {_g(s, "id"): s for s in steps}
    for s in steps:
        if _type(s) != "condition":
            continue
        reach = _reachable(steps, entry)
        sid = _g(s, "id")
        if sid in reach:
            continue
        producers = [p for p in deps.get(sid) or [] if p in reach and p in by_id]
        if not producers:
            continue
        # attach after the last producer (and its whole group, which must agree)
        producer = _dependency_order(producers, deps)[-1]
        group = _g(by_id[producer], "parallel_group")
        members = [m for m in steps if group and _g(m, "parallel_group") == group] or [by_id[producer]]
        for m in members:
            before = list(_g(m, "next_steps") or [])
            if sid not in before:
                old_next = before
                _set(m, "next_steps", [sid])
                changes.append(f"{_g(m, 'id')}: {old_next} → {[sid]} (condition)")
                # the condition continues where the producer used to go, unless it routes explicitly
                cfg = _cfg(s)
                if old_next and not (cfg.get("true_step") or cfg.get("false_step")) and not _g(s, "next_steps"):
                    _set(s, "next_steps", old_next[:1])
    return changes


# --------------------------------------------------------------------------- layer
def _pin_activity(ctx: PipelineContext, step_id: str, tool_name: Optional[str], config: Dict[str, Any]) -> None:
    if not tool_name:
        return
    md = ctx.metadata
    if (md.get("activity_bindings") or {}).get(step_id) == tool_name:
        version = (md.get("activity_versions") or {}).get(step_id)
        if version is not None:
            config["tool_version"] = version
        req = (md.get("activity_requirements") or {}).get(step_id)
        if req:
            config["code_requirement"] = req
        return
    inv = ctx.workflow_spec.inventory if isinstance(ctx.workflow_spec.inventory, dict) else {}
    for a in inv.get("activities") or []:
        if isinstance(a, dict) and a.get("name") == tool_name and a.get("version") is not None:
            config["tool_version"] = a["version"]
            return


def _capability_deps(spec: Any) -> Dict[str, List[str]]:
    return {c.id: list(c.depends_on or []) for c in spec.capabilities or []}


class StepTopologyLayer(WorkflowDecisionLayer):
    name = "step_topology"
    label = "Design the workflow graph"
    phase = "step_topology"
    process_view = "topology"
    uses_prerequisites = True
    rewindable = True
    timeout_ms = LONG_TIMEOUT_MS
    status_message = "Designing the workflow graph…"

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.prompts_decisions import STEP_TOPOLOGY_SYSTEM_PROMPT, STEP_TOPOLOGY_USER_PROMPT

        spec = ctx.workflow_spec
        md = ctx.metadata
        bound = md.get("activity_bindings") or {}
        caps = [{"id": c.id, "name": c.name, "purpose": c.purpose, "kind": c.kind, "depends_on": c.depends_on,
                 "parallelisable": c.parallelisable, "bound_activity": bound.get(c.id)
                 or (md.get("database_query_bindings") or {}).get(c.id)}
                for c in spec.capabilities or [] if not c.expanded_from]
        modes = {c.id: {"kind": c.kind, "connector_id": c.connector_id} for c in spec.capabilities or []
                 if not c.expanded_from}
        agents = [{"capability_id": cid, "agent_id": r.get("agent_id"), "agent_name": r.get("agent_name"),
                   "output_contract": r.get("output_contract")}
                  for cid, r in (spec.provisioned_agents or {}).items()]
        inv = spec.inventory if isinstance(spec.inventory, dict) else {}
        acts = [{"name": a.get("name"), "description": a.get("description")} for a in inv.get("activities") or []
                if isinstance(a, dict)]
        user = STEP_TOPOLOGY_USER_PROMPT.format(
            goal=spec.goal, capabilities=json.dumps(caps, ensure_ascii=False, default=str),
            modes=json.dumps(modes, ensure_ascii=False), agents=json.dumps(agents, ensure_ascii=False, default=str),
            activities=json.dumps(acts, ensure_ascii=False, default=str)[:12000],
            connectors=inv.get("connector_descriptions") or "(none)")
        return STEP_TOPOLOGY_SYSTEM_PROMPT, user

    def _bind(self, ctx: PipelineContext, sid: str, stype: str, binding: Dict[str, Any],
              caps: Dict[str, Any]) -> Dict[str, Any]:
        spec = ctx.workflow_spec
        md = ctx.metadata
        config: Dict[str, Any] = {}
        if stype == "agent":
            record = (spec.provisioned_agents or {}).get(sid) or {}
            agent_id = record.get("agent_id") or binding.get("agent_id")
            known = {r.get("agent_id") for r in (spec.provisioned_agents or {}).values()}
            inv = spec.inventory if isinstance(spec.inventory, dict) else {}
            known |= {a.get("id") for a in inv.get("all_agents") or [] if isinstance(a, dict)}
            if agent_id and agent_id in known:
                config["agent_id"] = agent_id
        elif stype == "tool":
            name = (md.get("activity_bindings") or {}).get(sid) or \
                (md.get("database_query_bindings") or {}).get(sid) or binding.get("tool_name")
            if name:
                config["tool_name"] = name
                _pin_activity(ctx, sid, name, config)
        elif stype == "connector":
            cap = caps.get(sid)
            cid = (cap.connector_id if cap is not None else None) or binding.get("connector_id")
            if cid:
                config["connector_id"] = cid
            if binding.get("connector_name"):
                config["connector_name"] = binding["connector_name"]
        elif stype == "condition":
            for k in ("true_step", "false_step"):
                if binding.get(k):
                    config[k] = binding[k]
        return config

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        spec = ctx.workflow_spec
        raw = data.get("steps") if isinstance(data.get("steps"), list) else []
        if not raw:
            raise ValueError("The topology has no steps.")
        caps = {c.id: c for c in spec.capabilities or []}
        steps: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        for i, s in enumerate(raw):
            if not isinstance(s, dict):
                continue
            sid = str(s.get("id") or f"step_{i + 1}")
            base, n = sid, 2
            while sid in seen:
                sid, n = f"{base}_{n}", n + 1
            seen.add(sid)
            stype = s.get("type") if s.get("type") in _VALID_TYPES else "agent"
            binding = s.get("binding") if isinstance(s.get("binding"), dict) else {
                k: s.get(k) for k in BINDING_KEYS if s.get(k)}
            cap = caps.get(sid)
            steps.append({"id": sid, "name": str(s.get("name") or (cap.name if cap else sid))[:200], "type": stype,
                          "description": str(s.get("description") or (cap.purpose if cap else "") or "")[:500],
                          "next_steps": [str(n) for n in s.get("next_steps") or [] if n],
                          "parallel_group": s.get("parallel_group") or None,
                          "config": self._bind(ctx, sid, stype, binding, caps)})
        self._finish(ctx, steps, data.get("entry_step"), str(data.get("reasoning") or ""))

    def _finish(self, ctx: PipelineContext, steps: List[Dict[str, Any]], entry: Any, reasoning: str) -> None:
        spec = ctx.workflow_spec
        ids = {s["id"] for s in steps}
        for s in steps:
            s["next_steps"] = [n for n in s["next_steps"] if n in ids and n != s["id"]]
            for k in ("true_step", "false_step"):
                if s["config"].get(k) and s["config"][k] not in ids:
                    s["config"].pop(k)
        deps = _capability_deps(spec)
        changes = normalise_graph(steps, deps)
        entry = entry if entry in ids else steps[0]["id"]
        changes += _wire_unreachable_conditions(steps, entry, deps)
        if changes:
            ctx.metadata.setdefault("topology_repairs", []).extend(changes)
        spec.topology = {"name": spec.workflow_name, "description": spec.description, "entry_step": entry,
                         "steps": steps}
        ctx.emit("topology", {"entry_step": entry, "steps": [{"id": s["id"], "type": s["type"],
                                                               "next_steps": s["next_steps"],
                                                               "parallel_group": s["parallel_group"]} for s in steps],
                              "repairs": changes, "reasoning": reasoning[:1000]})
        ctx.set_layer_summary(self.name, f"{len(steps)} steps" + (f", {len(changes)} repair(s)" if changes else "")
                              + ".")

    def fallback(self, ctx: PipelineContext) -> None:
        spec = ctx.workflow_spec
        caps_list = [c for c in spec.capabilities or [] if not c.expanded_from]
        ordered = sorted(caps_list, key=lambda c: len(c.depends_on or []))
        caps = {c.id: c for c in spec.capabilities or []}
        steps: List[Dict[str, Any]] = []
        for i, c in enumerate(ordered):
            stype = "tool" if c.kind == "activity" else ("connector" if c.kind == "connector" else "agent")
            steps.append({"id": c.id, "name": c.name, "type": stype, "description": (c.purpose or "")[:500],
                          "next_steps": [ordered[i + 1].id] if i + 1 < len(ordered) else [], "parallel_group": None,
                          "config": self._bind(ctx, c.id, stype, {}, caps)})
        if not steps:
            ctx.emit("fatal_error", {"message": "Could not build a workflow graph from the goal."})
            ctx.set_error("Topology construction failed")
            return
        self._finish(ctx, steps, steps[0]["id"], "Composed locally — a linear chain of the capabilities.")
