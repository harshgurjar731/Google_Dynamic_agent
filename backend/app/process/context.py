"""Shapes selected process documents into a context every decision layer can read.

Every element gets a stable reference id (``stage:x``, ``control:y`` …). ``render``
gives each layer its own capped view; over budget it sheds detail (compact stage
lines) before cutting lines from the longest section, so short sections such as the
mandatory controls stay whole. Also provides ranking text, derived requirements and
the ``process_knowledge`` SSE payload. Pure: no I/O.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from app.process import levels

_VIEW_CHARS = 10000
_SECTIONS = ("stages", "controls", "exceptions", "risks", "regulations", "actors", "kpis", "data_entities")
_PREFIX = {"stages": "stage", "controls": "control", "exceptions": "exception", "risks": "risk",
           "regulations": "regulation", "actors": "actor", "kpis": "kpi", "data_entities": "data"}
V2_SECTIONS = ("intervention", "execution_profile", "integrations", "governance", "agent_design", "knowledge", "data",
               "evidence", "recommendation")
_INTEGRATION_PREFIX = {"systems": "system", "connectors": "connector", "third_party_services": "service"}

_GUARDRAIL_VIEWS = {"guardrails", "guardrail", "input_guardrails", "output_guardrails", "guardrail_design",
                    "safety", "workflow_guardrails"}
_RULES_VIEWS = {"rules", "business_rules", "agent_rules", "rule_design"}
_TOOL_VIEWS = {"tools", "agent_tools", "connectors", "libraries", "tool_selection", "connector_selection",
               "library_selection", "capabilities"}
_FLOW_VIEWS = {"decomposition", "topology", "revision"}


def _view_chars() -> int:
    try:
        from app.config import settings

        return max(2000, int(getattr(settings, "PROCESS_VIEW_CHARS", _VIEW_CHARS) or _VIEW_CHARS))
    except Exception:  # noqa: BLE001
        return _VIEW_CHARS


def _slug(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")


def _ref(prefix: str, item: Dict[str, Any]) -> Optional[str]:
    key = _slug(item.get("id") or item.get("name") or item.get("term"))
    return f"{prefix}:{key}" if key else None


def _list(v: Any) -> List[Any]:
    return v if isinstance(v, list) else []


# --------------------------------------------------------------------------- build
def build(documents: List[Dict[str, Any]], mode: str = "none", message: str = "",
          candidates: Optional[List[Dict[str, Any]]] = None, scope_label: str = "") -> Dict[str, Any]:
    docs = [d for d in documents or [] if isinstance(d, dict) and isinstance(d.get("content"), dict)]
    ctx: Dict[str, Any] = {"enabled": bool(docs), "mode": mode, "message": message, "scope_label": scope_label,
                           "documents": [], "candidates": list(candidates or []), "refs": {}}
    for s in _SECTIONS:
        ctx[s] = []
    for s in V2_SECTIONS:
        ctx[s] = None
    if not docs:
        ctx.update(process={}, objective="", scope={}, triggers=[], glossary=[])
        return ctx
    primary = docs[0]["content"]
    ctx["process"] = dict(primary.get("process") or {})
    ctx["objective"] = str(primary.get("objective") or "")
    ctx["scope"] = primary.get("scope") if isinstance(primary.get("scope"), dict) else {}
    ctx["triggers"] = [t for t in _list(primary.get("triggers")) if isinstance(t, dict)]
    ctx["glossary"] = [g for g in _list(primary.get("glossary")) if isinstance(g, dict)]
    ctx["template_version"] = str(primary.get("template_version") or "")
    for s in V2_SECTIONS:
        if isinstance(primary.get(s), dict):
            ctx[s] = primary[s]
    for i, d in enumerate(docs):
        content = d["content"]
        role = "primary" if i == 0 else "related"
        ctx["documents"].append({"id": d.get("id"), "title": d.get("title") or _title(content),
                                 "version": d.get("version"), "concept_id": d.get("concept_id"),
                                 "source": d.get("source"), "path": d.get("path"), "label": d.get("label"),
                                 "stats": d.get("stats") or {}, "role": role})
        for section in _SECTIONS:
            raw = content.get(section)
            items = levels.leveled(raw, section) if section in levels.SECTIONS else \
                [dict(x) for x in _list(raw) if isinstance(x, dict)]
            for item in items:
                ref = _ref(_PREFIX[section], item)
                if not ref or ref in ctx["refs"]:
                    continue  # the primary wins a duplicate
                if i > 0:
                    item["_from"] = ctx["documents"][-1]["title"]
                item["ref"] = ref
                ctx[section].append(item)
                ctx["refs"][ref] = {"type": _PREFIX[section], "label": item.get("name") or item.get("description")
                                    or item.get("id") or ref, "document_id": d.get("id"),
                                    "document_version": d.get("version"), "concept_id": d.get("concept_id")}
        if i == 0 and isinstance(content.get("integrations"), dict):
            for key, prefix in _INTEGRATION_PREFIX.items():
                for item in _list(content["integrations"].get(key)):
                    if isinstance(item, dict):
                        ref = _ref(prefix, item)
                        if ref and ref not in ctx["refs"]:
                            ctx["refs"][ref] = {"type": prefix, "label": item.get("name") or item.get("id"),
                                                "document_id": d.get("id"), "document_version": d.get("version"),
                                                "concept_id": d.get("concept_id")}
    return ctx


def _title(content: Dict[str, Any]) -> str:
    proc = content.get("process") if isinstance(content.get("process"), dict) else {}
    return str(proc.get("name") or proc.get("id") or "Process")


# --------------------------------------------------------------------------- lines
def _control_flag(c: Dict[str, Any]) -> str:
    level = c.get("level")
    if level == levels.BUSINESS:
        return " (business, MANDATORY)"
    if level == levels.TECHNICAL:
        return " (technical, advisory)"
    return " (MANDATORY)" if c.get("mandatory") else ""


def _kpi_flag(k: Dict[str, Any]) -> str:
    return f" ({k['level']})" if k.get("level") in levels.LEVELS else ""


def _from(item: Dict[str, Any]) -> str:
    return f" — from {item['_from']}" if item.get("_from") else ""


def _stage_line(s: Dict[str, Any], view: str, compact: bool) -> List[str]:
    who = s.get("actor_type") or ""
    if s.get("actor"):
        who = f"{who}: {s['actor']}" if who else s["actor"]
    line = f"- [{s['ref']}] {s.get('name') or s.get('id')}" + (f" ({who})" if who else "") + \
           (f": {s['purpose']}" if s.get("purpose") else "") + _from(s)
    out = [line]
    show_io = not compact or view == "data_flow"
    if show_io and (s.get("inputs") or s.get("outputs")):
        out.append(f"    in: {', '.join(map(str, _list(s.get('inputs')))) or '-'}; "
                   f"out: {', '.join(map(str, _list(s.get('outputs')))) or '-'}")
    deps = _list(s.get("depends_on"))
    if deps:
        out.append(f"    after: {', '.join(map(str, deps))}")
    if s.get("controls") and not compact:
        out.append(f"    controls: {', '.join(map(str, _list(s.get('controls'))))}")
    decision = s.get("decision") if isinstance(s.get("decision"), dict) else None
    if decision and not (compact and view == "agent_instructions"):
        q = decision.get("question") or "decision"
        outs = []
        for o in _list(decision.get("outcomes")):
            if isinstance(o, dict):
                piece = str(o.get("label") or "")
                if o.get("condition"):
                    piece += f" if {o['condition']}"
                if o.get("next_stage"):
                    piece += f" → {o['next_stage']}"
                outs.append(piece)
        out.append(f"    decides: {q} — " + "; ".join(outs))
    return out


def _control_line(c: Dict[str, Any]) -> str:
    applies = _list(c.get("applies_to"))
    return f"- [{c['ref']}]{_control_flag(c)} {c.get('description') or c.get('id')}" + \
           (f" (at: {', '.join(map(str, applies))})" if applies else "") + \
           (f" [regulation: {c['regulation']}]" if c.get("regulation") else "") + _from(c)


def _simple(items: List[Dict[str, Any]], fields: Tuple[str, ...]) -> List[str]:
    out = []
    for it in items:
        text = " — ".join(str(it[f]) for f in fields if it.get(f))
        out.append(f"- [{it['ref']}] {text}{_from(it)}")
    return out


def _risk_lines(ctx: Dict[str, Any]) -> List[str]:
    out = []
    for r in ctx["risks"]:
        meta = "/".join(x for x in (r.get("likelihood"), r.get("impact")) if x)
        out.append(f"- [{r['ref']}] {r.get('description') or r.get('id')}" + (f" ({meta})" if meta else "") +
                   (f"; mitigation: {r['mitigation']}" if r.get("mitigation") else "") + _from(r))
    return out


def _kpi_lines(ctx: Dict[str, Any]) -> List[str]:
    return [f"- [{k['ref']}]{_kpi_flag(k)} {k.get('name')}" + (f": {k['target']}" if k.get("target") else "") +
            (f" — {k['description']}" if k.get("description") else "") for k in ctx["kpis"]]


def _data_lines(ctx: Dict[str, Any]) -> List[str]:
    out = []
    for d in ctx["data_entities"]:
        fields = ", ".join(map(str, _list(d.get("fields"))))
        out.append(f"- [{d['ref']}] {d.get('name')}" + (f" ({d['classification']})" if d.get("classification") else "")
                   + (f": {fields}" if fields else "") + _from(d))
    return out


def _actor_lines(ctx: Dict[str, Any]) -> List[str]:
    return [f"- [{a['ref']}] {a.get('name') or a.get('id')}" + (f" ({a['type']})" if a.get("type") else "") +
            (f": {a['role']}" if a.get("role") else "") for a in ctx["actors"]]


def _header_parts(ctx: Dict[str, Any], with_scope: bool = True) -> List[Tuple[str, List[str]]]:
    parts: List[Tuple[str, List[str]]] = []
    if ctx.get("objective"):
        parts.append(("Objective", [ctx["objective"]]))
    scope = ctx.get("scope") or {}
    if with_scope and (scope.get("in_scope") or scope.get("out_of_scope")):
        lines = []
        if scope.get("in_scope"):
            lines.append("In scope: " + "; ".join(map(str, scope["in_scope"])))
        if scope.get("out_of_scope"):
            lines.append("Out of scope: " + "; ".join(map(str, scope["out_of_scope"])))
        parts.append(("Scope", lines))
    if ctx.get("triggers"):
        parts.append(("Triggers", [f"- {t.get('description') or t.get('id')}" for t in ctx["triggers"]]))
    return parts


def _mandatory(ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [c for c in ctx["controls"] if c.get("mandatory")]


def _v2_view(ctx: Dict[str, Any], view: str) -> List[Tuple[str, List[str]]]:
    parts: List[Tuple[str, List[str]]] = []
    iv, ep, gov = ctx.get("intervention") or {}, ctx.get("execution_profile") or {}, ctx.get("governance") or {}
    design, integ, know = ctx.get("agent_design") or {}, ctx.get("integrations") or {}, ctx.get("knowledge") or {}

    def kv(d: Dict[str, Any], keys: Tuple[str, ...]) -> List[str]:
        out = []
        for k in keys:
            v = d.get(k)
            if isinstance(v, dict):
                v = ", ".join(f"{a}={b}" for a, b in v.items() if b not in (None, "", []))
            elif isinstance(v, list):
                v = ", ".join(map(str, v))
            if v not in (None, "", []):
                out.append(f"- {k}: {v}")
        return out

    if iv and view in _FLOW_VIEWS | {"design", "execution_mode"}:
        lines = kv(iv, ("implementation_type", "category", "mode", "description"))
        if lines:
            parts.append(("Intended intervention", lines))
    if ep and view in _FLOW_VIEWS | {"design", "execution_mode", "agent_instructions"}:
        lines = kv(ep, ("workflow_determinism", "interaction_mode", "trigger", "task_horizon", "input_variability",
                        "memory_need", "volume", "latency"))
        if lines:
            parts.append(("Execution profile", lines))
    if gov and (view in _GUARDRAIL_VIEWS | _RULES_VIEWS | {"design", "agent_instructions", "execution_mode"}):
        lines = kv(gov, ("action_authority", "reversibility", "human_oversight", "risk", "responsible_ai_controls"))
        if lines:
            parts.append(("Governance and oversight", lines))
    if design and view in {"design", "decomposition", "topology"}:
        lines = kv(design, ("primary_type", "patterns"))
        lines += [f"- agent: {a.get('name')}" + (f" — {a['role']}" if a.get("role") else "")
                  for a in _list(design.get("agents")) if isinstance(a, dict)]
        if lines:
            parts.append(("Declared agent design", lines))
    if integ and view in _TOOL_VIEWS | {"design", "execution_mode", "data_flow"}:
        lines = []
        for key, prefix in _INTEGRATION_PREFIX.items():
            for it in _list(integ.get(key)):
                if not isinstance(it, dict):
                    continue
                extra = it.get("access") or it.get("target") or it.get("purpose") or ""
                ops = ", ".join(map(str, _list(it.get("operations"))))
                lines.append(f"- [{_ref(prefix, it)}] {it.get('name') or it.get('id')}" +
                             (f" ({extra})" if extra else "") + (f": {ops}" if ops else "") +
                             (" — requires approval" if it.get("requires_approval") else ""))
        if lines:
            parts.append(("Systems and integrations", lines))
    if know and view in _TOOL_VIEWS | {"design", "agent_instructions"}:
        lines = [f"- {s.get('name')}" + (f" ({s['type']})" if s.get("type") else "") +
                 (f" at {s['location']}" if s.get("location") else "")
                 for s in _list(know.get("sources")) if isinstance(s, dict)]
        if lines:
            parts.append(("Knowledge sources", lines))
    return parts


def _view_parts(ctx: Dict[str, Any], view: str, focus: Any = None, compact: bool = False) -> List[Tuple[str, List[str]]]:
    stages = ctx["stages"]
    parts: List[Tuple[str, List[str]]] = []

    def stage_block() -> List[str]:
        out: List[str] = []
        for s in stages:
            out.extend(_stage_line(s, view, compact))
        return out

    if view in _FLOW_VIEWS:
        parts += _header_parts(ctx)
        parts.append(("Stages, in order", stage_block()))
        if _mandatory(ctx):
            parts.append(("Mandatory controls", [_control_line(c) for c in _mandatory(ctx)]))
        if view != "decomposition" and ctx["exceptions"]:
            parts.append(("Exceptions", _simple(ctx["exceptions"], ("description", "handling"))))
    elif view == "execution_mode":
        parts.append(("Who performs each stage", [
            f"- [{s['ref']}] {s.get('name') or s.get('id')}: {s.get('actor_type') or 'unspecified'}"
            + (f" ({s['actor']})" if s.get("actor") else "") + (f", execution {s['execution']}" if s.get("execution")
                                                                else "") for s in stages]))
        if ctx["actors"]:
            parts.append(("Actors", _actor_lines(ctx)))
    elif view == "data_flow":
        parts.append(("Stage inputs and outputs", stage_block()))
        if ctx["data_entities"]:
            parts.append(("Data entities", _data_lines(ctx)))
    elif view in _GUARDRAIL_VIEWS:
        if ctx["risks"]:
            parts.append(("Risks", _risk_lines(ctx)))
        if ctx["controls"]:
            parts.append(("Controls", [_control_line(c) for c in ctx["controls"]]))
        if ctx["regulations"]:
            parts.append(("Regulations", _simple(ctx["regulations"], ("name", "requirement", "jurisdiction"))))
        sensitive = [d for d in ctx["data_entities"] if d.get("classification") in ("pii", "financial")]
        if sensitive:
            parts.append(("Sensitive data", [f"- [{d['ref']}] {d.get('name')} ({d.get('classification')})"
                                             for d in sensitive]))
    elif view in _RULES_VIEWS:
        if ctx["controls"]:
            parts.append(("Controls", [_control_line(c) for c in ctx["controls"]]))
        if ctx["regulations"]:
            parts.append(("Regulations", _simple(ctx["regulations"], ("name", "requirement", "jurisdiction"))))
    elif view in _TOOL_VIEWS:
        parts.append(("Stages", stage_block()))
        if ctx["actors"]:
            parts.append(("Systems and actors", _actor_lines(ctx)))
        if ctx["data_entities"]:
            parts.append(("Data", _data_lines(ctx)))
    elif view == "design":
        target = None
        if focus:
            f = _slug(focus.get("id") if isinstance(focus, dict) else focus)
            target = next((s for s in stages if _slug(s.get("id")) == f or s["ref"] == f"stage:{f}"), None)
        if target:
            parts.append(("Focused stage", _stage_line(target, view, compact)))
            ids = set(_list(target.get("controls")))
            related = [c for c in ctx["controls"] if c.get("id") in ids or target.get("id") in _list(c.get("applies_to"))]
            if related:
                parts.append(("Controls at this stage", [_control_line(c) for c in related]))
            exc = [e for e in ctx["exceptions"] if target.get("id") in _list(e.get("applies_to"))]
            if exc:
                parts.append(("Exceptions at this stage", _simple(exc, ("description", "handling"))))
        else:
            parts += _header_parts(ctx, with_scope=False)
            parts.append(("Stages", stage_block()))
            if _mandatory(ctx):
                parts.append(("Mandatory controls", [_control_line(c) for c in _mandatory(ctx)]))
        if ctx["risks"]:
            parts.append(("Risks", _risk_lines(ctx)))
        if ctx["regulations"]:
            parts.append(("Regulations", _simple(ctx["regulations"], ("name", "requirement"))))
    elif view == "agent_instructions":
        parts += _header_parts(ctx, with_scope=True)
        parts.append(("Stages", stage_block()))
        if ctx["controls"]:
            parts.append(("Controls", [_control_line(c) for c in ctx["controls"]]))
        if ctx["exceptions"]:
            parts.append(("Exceptions", _simple(ctx["exceptions"], ("description", "handling", "escalate_to"))))
        if ctx["risks"]:
            parts.append(("Risks", _risk_lines(ctx)))
        if ctx["kpis"]:
            parts.append(("KPIs", _kpi_lines(ctx)))
        if ctx["glossary"]:
            parts.append(("Glossary", [f"- {g.get('term')}: {g.get('definition')}" for g in ctx["glossary"]]))
    else:
        parts += _header_parts(ctx)
        parts.append(("Stages", stage_block()))
        if _mandatory(ctx):
            parts.append(("Mandatory controls", [_control_line(c) for c in _mandatory(ctx)]))
    parts += _v2_view(ctx, view)
    return [(t, lines) for t, lines in parts if lines]


def _join(parts: List[Tuple[str, List[str]]]) -> str:
    return "\n\n".join(f"{title}:\n" + "\n".join(lines) for title, lines in parts)


_KEEP_WHOLE = frozenset({"Mandatory controls"})  # never trimmed: a planner must see every enforced control


def _fit(parts: List[Tuple[str, List[str]]], budget: int) -> List[Tuple[str, List[str]]]:
    parts = [(t, list(lines)) for t, lines in parts]
    cut = {t: 0 for t, _ in parts}
    while len(_join(_with_notes(parts, cut))) > budget:
        cuttable = [i for i in range(len(parts)) if len(parts[i][1]) > 1 and parts[i][0] not in _KEEP_WHOLE]
        if not cuttable:
            break
        idx = max(cuttable, key=lambda i: sum(len(x) for x in parts[i][1]))
        title, lines = parts[idx]
        lines.pop()
        cut[title] += 1
    return _with_notes(parts, cut)


def _with_notes(parts: List[Tuple[str, List[str]]], cut: Dict[str, int]) -> List[Tuple[str, List[str]]]:
    return [(t, lines + ([f"… ({cut[t]} more lines cut to fit)"] if cut.get(t) else [])) for t, lines in parts]


def _framing(ctx: Dict[str, Any]) -> str:
    proc = ctx.get("process") or {}
    primary = (ctx.get("documents") or [{}])[0]
    name = proc.get("name") or primary.get("title") or "process"
    version = primary.get("version")
    origin = ctx.get("mode") or "inventory"
    head = f'── PROCESS KNOWLEDGE: "{name}"' + (f" v{version}" if version else "") + f" ({origin}) ──"
    return (head + "\nA reference process for this request. Follow it where it fits; the user's request wins on any "
            "conflict. Ids in [brackets] are reference ids.")


def render(ctx: Dict[str, Any], view: str, focus: Any = None) -> str:
    if not ctx or not ctx.get("enabled"):
        return ""
    budget = _view_chars()
    parts = _view_parts(ctx, view, focus)
    body = _join(parts)
    if len(body) > budget:
        parts = _view_parts(ctx, view, focus, compact=True)
        body = _join(parts)
        if len(body) > budget:
            body = _join(_fit(parts, budget))
    return _framing(ctx) + "\n\n" + body if body else ""


# --------------------------------------------------------------------------- ranking text
def query_text(ctx: Dict[str, Any], limit: int = 4000) -> str:
    if not ctx or not ctx.get("enabled"):
        return ""
    proc = ctx.get("process") or {}
    bits = [str(proc.get("name") or ""), ctx.get("objective") or ""]
    bits += [str(t.get("description") or "") for t in ctx.get("triggers") or []]
    bits += [f"{s.get('name')}: {s.get('purpose') or ''}" for s in ctx["stages"]]
    bits += [str(c.get("description") or "") for c in ctx["controls"]]
    bits += [str(r.get("description") or "") for r in ctx["risks"]]
    bits += [str(r.get("name") or "") for r in ctx["regulations"]]
    return ". ".join(b.strip() for b in bits if b and b.strip())[:limit]


def stage_texts(ctx: Dict[str, Any], limit: int = 1500) -> Dict[str, str]:
    if not ctx or not ctx.get("enabled"):
        return {}
    out: Dict[str, str] = {}
    for s in ctx["stages"]:
        sid = s.get("id")
        ids = set(_list(s.get("controls")))
        bits = [str(s.get("name") or ""), str(s.get("purpose") or "")]
        bits += [str(c.get("description") or "") for c in ctx["controls"]
                 if c.get("id") in ids or sid in _list(c.get("applies_to"))]
        bits += [str(r.get("description") or "") for r in ctx["risks"] if sid in _list(r.get("applies_to"))]
        outputs = set(map(str, _list(s.get("outputs")))) | set(map(str, _list(s.get("inputs"))))
        bits += [f"{d.get('name')} ({d.get('classification') or ''})" for d in ctx["data_entities"]
                 if d.get("name") in outputs or sid in _list(d.get("produced_by"))]
        out[s["ref"]] = ". ".join(b for b in bits if b)[:limit]
    return out


def derived_requirements(content: Any) -> Dict[str, str]:
    if not isinstance(content, dict):
        return {}
    ep = content.get("execution_profile") if isinstance(content.get("execution_profile"), dict) else {}
    out: Dict[str, str] = {}
    horizon = ep.get("task_horizon")
    if horizon:
        out["complexity"] = {"single_step": "simple", "few_steps": "moderate"}.get(horizon, "complex")
    if ep.get("interaction_mode") == "user_dialogue":
        out["task_type"] = "conversation"
    return out


def refs_instruction(extra: str = "") -> str:
    text = ('\n\nIn your JSON, add a top-level "process_refs" array listing the process reference ids (the ids in '
            '[brackets] above) you actually used, each as {"ref": "<id>", "how": "<one short sentence>"}. Copy the '
            "ids verbatim; do not invent ids.")
    return text + (f" {extra}" if extra else "")


def summary_line(ctx: Dict[str, Any]) -> str:
    if not ctx or not ctx.get("enabled"):
        return (ctx or {}).get("message") or "No process knowledge."
    docs = ctx.get("documents") or []
    primary = docs[0] if docs else {}
    name = (ctx.get("process") or {}).get("name") or primary.get("title") or "process"
    more = f" + {len(docs) - 1} related" if len(docs) > 1 else ""
    return f"{name} v{primary.get('version') or 1} ({ctx.get('mode')}){more}: {len(ctx['stages'])} stages, " \
           f"{len(ctx['controls'])} controls"


def to_event(ctx: Optional[Dict[str, Any]], enabled: Optional[bool] = None, message: Optional[str] = None,
             mode: Optional[str] = None, candidates: Optional[List[Dict[str, Any]]] = None,
             scope_label: Optional[str] = None) -> Dict[str, Any]:
    ctx = ctx or {}
    return {"enabled": bool(ctx.get("enabled")) if enabled is None else bool(enabled),
            "mode": mode or ctx.get("mode") or "none",
            "message": message if message is not None else ctx.get("message", ""),
            "scope_label": scope_label if scope_label is not None else ctx.get("scope_label", ""),
            "documents": ctx.get("documents") or [],
            "candidates": candidates if candidates is not None else ctx.get("candidates") or [],
            "summary": summary_line(ctx) if ctx.get("enabled") else (message or ctx.get("message") or ""),
            "counts": {s: len(ctx.get(s) or []) for s in _SECTIONS}}
