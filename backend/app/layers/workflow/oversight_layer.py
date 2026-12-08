"""``OversightPlacementLayer``: a deterministic layer after topology and before data flow.
It stamps each agent step with its runtime archetype, inserts human review steps and
gates where the oversight says, and puts approvals in front of connector steps whose
operations require approval.

It edits the planned graph (``spec.topology.steps``, and ``spec.dag.steps`` when a DAG
already exists), so the review steps it adds are wired by the data-flow layer. Inserted
steps carry ``config.oversight = True``; data flow keeps their config as placed.

The gate's ``fallback_step`` is the review: an answer the gate cannot read goes to a
person, not past them. Reviews are spliced in after a whole parallel group, never between
its members. Human-on-the-loop oversight inserts no step; the agent step opens a
monitoring entry at run time.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from app.core.context import PipelineContext
from app.core.layer import NextFn
from app.layers.workflow.base import WorkflowStepLayer

logger = logging.getLogger(__name__)

_COMPARISON = re.compile(r"^\s*([A-Za-z_][\w.]*)\s*(>=|<=|>|<|==|!=)\s*(-?[\d.]+)\s*$")
_REVIEW_INSTRUCTIONS = "Approve to continue, correct the values that are wrong, or reject to stop."
_UNITS = (("business day", 86400), ("working day", 86400), ("minute", 60), ("min", 60), ("hour", 3600),
          ("day", 86400), ("h", 3600), ("d", 86400), ("m", 60))


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _runtime_archetype(arch: Any) -> Dict[str, Any]:
    oversight = _get(arch, "oversight") or {}
    if not isinstance(oversight, dict):
        oversight = oversight.to_dict() if hasattr(oversight, "to_dict") else dict(vars(oversight))
    subs = _get(arch, "sub_agents") or []
    return {"primary_type": _get(arch, "primary_type") or "none", "patterns": list(_get(arch, "patterns") or []),
            "max_tool_rounds": _get(arch, "max_tool_rounds"),
            "reflection_criteria": list(_get(arch, "reflection_criteria") or []), "reflection_passes": 1,
            "oversight": oversight,
            "handoffs": any(isinstance(s, dict) and s.get("capability_id") for s in subs)}


def _sla_seconds(text: Any) -> Optional[int]:
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return int(text)
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([A-Za-z ]+?)s?\s*$", str(text).strip().lower())
    if not m:
        return None
    n, unit = float(m.group(1)), m.group(2).strip()
    for name, secs in _UNITS:
        if unit == name or unit == name + "s":
            return int(n * secs)
    return None


def _steps_lists(spec: Any) -> List[List[Dict[str, Any]]]:
    out = []
    for holder in (spec.topology, spec.dag):
        if isinstance(holder, dict) and isinstance(holder.get("steps"), list):
            out.append(holder)
    return out


class _Graph:
    """Editing helpers over one step list (and its holder's entry step)."""

    def __init__(self, holder: Dict[str, Any], workflow_name: str) -> None:
        self.holder = holder
        self.steps: List[Dict[str, Any]] = holder["steps"]
        self.workflow_name = workflow_name

    def by_id(self) -> Dict[str, Dict[str, Any]]:
        return {s["id"]: s for s in self.steps}

    def unique(self, base: str) -> str:
        ids = set(self.by_id())
        if base not in ids:
            return base
        n = 2
        while f"{base}_{n}" in ids:
            n += 1
        return f"{base}_{n}"

    def group_of(self, sid: str) -> List[Dict[str, Any]]:
        s = self.by_id().get(sid)
        g = s.get("parallel_group") if s else None
        return [x for x in self.steps if g and x.get("parallel_group") == g] or ([s] if s else [])

    def review(self, of: str, title: str, role: Optional[str], sla: Optional[int],
               next_steps: List[str], **extra: Any) -> Dict[str, Any]:
        cfg: Dict[str, Any] = {"review_of": of, "title": title, "reviewer_role": role or "reviewer",
                               "instructions": _REVIEW_INSTRUCTIONS, "on_timeout": "fail",
                               "workflow_name": self.workflow_name, "oversight": True, **extra}
        if sla:
            cfg["sla_seconds"] = sla
        step = {"id": self.unique(f"review_{of}"), "type": "human_review", "name": title, "description": title[:500],
                "next_steps": list(next_steps), "parallel_group": None, "config": cfg}
        self.steps.append(step)
        return step

    def splice_after(self, sid: str, new_first: Dict[str, Any], new_last: Dict[str, Any]) -> None:
        """Makes the step's whole group go to ``new_first``; ``new_last`` continues where they went."""
        members = self.group_of(sid)
        old_next = list(members[0].get("next_steps") or [])
        for m in members:
            m["next_steps"] = [new_first["id"]]
        if not new_last.get("next_steps") and new_last.get("type") != "condition":
            new_last["next_steps"] = old_next

    def splice_before(self, sid: str, new: Dict[str, Any]) -> None:
        for s in self.steps:
            if s is new:
                continue
            s["next_steps"] = [new["id"] if n == sid else n for n in s.get("next_steps") or []]
            cfg = s.get("config") or {}
            for k in ("true_step", "false_step", "fallback_step"):
                if cfg.get(k) == sid:
                    cfg[k] = new["id"]
        new["next_steps"] = [sid]
        if self.holder.get("entry_step") == sid:
            self.holder["entry_step"] = new["id"]


class OversightPlacementLayer(WorkflowStepLayer):
    name = "oversight_placement"
    label = "Place human oversight"
    detail = "Insert the reviews, gates and approvals the oversight calls for."
    rewindable = True

    def _capability_for(self, ctx: PipelineContext, step: Dict[str, Any]) -> Any:
        spec = ctx.workflow_spec
        caps = {c.id: c for c in spec.capabilities or []}
        if step["id"] in caps:
            return caps[step["id"]]
        agent_id = (step.get("config") or {}).get("agent_id")
        for cid, rec in (spec.provisioned_agents or {}).items():
            if agent_id and rec.get("agent_id") == agent_id and cid in caps:
                return caps[cid]
        return None

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        spec = ctx.workflow_spec
        holders = _steps_lists(spec)
        if not holders:
            return await next(ctx)
        placed: List[Dict[str, Any]] = []
        stamped = 0
        for i, holder in enumerate(holders):
            graph = _Graph(holder, spec.workflow_name or "")
            log = placed if i == 0 else []
            stamped_here = self._place(ctx, graph, log)
            self._gate_connectors(ctx, graph, log)
            if i == 0:
                stamped = stamped_here
        ctx.emit("oversight", {"placed": placed, "stamped_agent_steps": stamped})
        ctx.set_layer_summary(self.name, f"{len(placed)} review(s)/gate(s) placed, {stamped} agent step(s) stamped.")
        return await next(ctx)

    def _place(self, ctx: PipelineContext, graph: _Graph, placed: List[Dict[str, Any]]) -> int:
        stamped = 0
        for step in [s for s in graph.steps if s.get("type") == "agent"]:
            cap = self._capability_for(ctx, step)
            arch = getattr(cap, "archetype", None) if cap is not None else None
            if not arch:
                continue
            cfg = step.setdefault("config", {})
            if cfg.get("archetype"):
                continue  # already stamped (re-run after a rewind)
            cfg["archetype"] = _runtime_archetype(arch)
            stamped += 1
            ov = cfg["archetype"]["oversight"] or {}
            if ov.get("model") != "human_in_the_loop":
                continue
            sid = step["id"]
            title = f"Review {cap.name}"
            role, sla = ov.get("reviewer_role"), _sla_seconds(ov.get("approval_sla"))
            applies = ov.get("applies_to") or "every_transaction"
            members = graph.group_of(sid)
            after = list(members[0].get("next_steps") or [])
            if applies in ("exceptions_only", "threshold_based"):
                expr = None
                if applies == "exceptions_only":
                    expr = f"{{{{step_{sid}_output.needs_review}}}} == True"
                else:
                    m = _COMPARISON.match(str(ov.get("threshold") or ""))
                    if m:
                        expr = f"{{{{step_{sid}_output.{m.group(1)}}}}} {m.group(2)} {m.group(3)}"
                if expr:
                    review = graph.review(sid, title, role, sla, after)
                    gate = {"id": graph.unique(f"gate_{sid}"), "type": "condition", "name": f"Needs review: {cap.name}",
                            "description": f"Send {cap.name} to a person when {applies.replace('_', ' ')}.",
                            "next_steps": [], "parallel_group": None,
                            "config": {"expression": expr, "true_step": review["id"],
                                       "false_step": after[0] if after else None, "fallback_step": review["id"],
                                       "oversight": True}}
                    if not after:
                        gate["config"].pop("false_step")
                    graph.steps.append(gate)
                    graph.splice_after(sid, gate, gate)
                    placed.append({"kind": "gate", "step": gate["id"], "review": review["id"], "of": sid,
                                   "expression": expr})
                    continue
                placed.append({"kind": "note", "of": sid,
                               "message": f"Threshold '{ov.get('threshold')}' is not a simple comparison; every "
                                          f"result is reviewed."})
                applies = "every_transaction"
            extra = {"sample_rate": float(ov.get("sample_rate") or 0.1)} if applies == "sample" else {}
            review = graph.review(sid, title, role, sla, [], **extra)
            graph.splice_after(sid, review, review)
            placed.append({"kind": "review", "step": review["id"], "of": sid, "applies_to": applies})
        return stamped

    def _gate_connectors(self, ctx: PipelineContext, graph: _Graph, placed: List[Dict[str, Any]]) -> None:
        from app.process import pipeline as process_pipeline

        pc = process_pipeline.active(ctx) or {}
        integ = pc.get("integrations") if isinstance(pc.get("integrations"), dict) else {}
        names = []
        for c in integ.get("connectors") or []:
            if isinstance(c, dict) and c.get("requires_approval"):
                names += [str(x).lower() for x in (c.get("name"), c.get("id")) if x]
        if not names:
            return
        for step in [s for s in graph.steps if s.get("type") == "connector"]:
            cfg = step.get("config") or {}
            label = " ".join(str(cfg.get(k) or "") for k in ("connector_name", "connector_id", "tool_name")).lower()
            if not any(n in label for n in names):
                continue
            already = any(s.get("type") == "human_review" and (s.get("config") or {}).get("review_of") == step["id"]
                          and step["id"] in (s.get("next_steps") or []) for s in graph.steps)
            if already:
                continue
            target = cfg.get("connector_name") or cfg.get("connector_id") or step["id"]
            review = graph.review(step["id"], f"Approve before {target}", None, None, [])
            graph.splice_before(step["id"], review)
            placed.append({"kind": "approval", "step": review["id"], "before": step["id"]})
