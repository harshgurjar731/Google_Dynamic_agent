"""The rule checks, as pure functions over plain data.

Agent creation config, user messages, tool calls, answers, tool-round limits,
workflow structure at validate time, run inputs, connector steps and step-result
redaction. Every check fails open (a failing rule is logged and skipped) and returns
outcome dicts; the callers record them.

Pipeline mode corrects instead of blocking, so an AI-designed agent conforms rather
than failing a run the user never configured. Inferred capability requirements only
warn. The runtime sensitive-data check sees only the data classes declared on the step
itself, not those inherited along the path (the validate-time check does).
"""
from __future__ import annotations

import functools
import json
import logging
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from app.rules.catalog import STRICTNESS

logger = logging.getLogger(__name__)

Outcome = Dict[str, Any]


def _outcome(rule: Dict[str, Any], checkpoint: str, outcome: str, message: str = "",
             detail: Optional[Dict[str, Any]] = None) -> Outcome:
    return {"rule_id": rule.get("id"), "rule_name": rule.get("name") or rule.get("id") or "", "rule": rule.get("name"),
            "type": rule.get("type"), "enforcement": rule.get("enforcement"), "checkpoint": checkpoint,
            "outcome": outcome, "message": message, "detail": detail or {}, "category": rule.get("category")}


def _of_type(rules: Iterable[Dict[str, Any]], *types: str) -> List[Dict[str, Any]]:
    return [r for r in (rules or []) if r.get("type") in types and r.get("enabled", True)]


def _safe(fn: Callable) -> Callable:
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - a failing rule is skipped (fail open)
            logger.warning("Rule check %s failed and was skipped: %s", fn.__name__, exc)
            return None
    return wrapper


def _params(rule: Dict[str, Any]) -> Dict[str, Any]:
    return rule.get("params") or {}


# --------------------------------------------------------------------------- personal data
_PII_PATTERNS: Dict[str, re.Pattern] = {
    "email": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "card": re.compile(r"\b(?:\d[ -]?){12,18}\d\b"),
    "phone": re.compile(r"(?<![\w+])\+?\d[\d ().-]{6,}\d(?!\w)"),
    "national_id": re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b[A-Z]{2}\d{6}[A-D]\b"),
    "ip": re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"),
}
_PII_ORDER = ("email", "card", "national_id", "ip", "phone")


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def redact(text: str, types: Optional[Iterable[str]] = None) -> Tuple[str, Dict[str, int]]:
    wanted = set(types or _PII_ORDER)
    counts: Dict[str, int] = {}
    if not isinstance(text, str) or not text:
        return text, counts
    for kind in _PII_ORDER:
        if kind not in wanted:
            continue
        pattern = _PII_PATTERNS[kind]

        def repl(m: re.Match, kind: str = kind) -> str:
            raw = m.group(0)
            digits = re.sub(r"\D", "", raw)
            if kind == "card" and not (13 <= len(digits) <= 19 and _luhn(digits)):
                return raw
            if kind == "phone" and len(digits) < 8:
                return raw
            counts[kind] = counts.get(kind, 0) + 1
            return f"[REDACTED {kind.upper()}]"

        text = pattern.sub(repl, text)
    return text, counts


# --------------------------------------------------------------------------- text matching
def _find_phrases(text: str, phrases: Iterable[str]) -> List[str]:
    low = (text or "").lower()
    return [p for p in (phrases or []) if p and p.lower() in low]


def _pattern_hits(text: str, params: Dict[str, Any]) -> List[str]:
    patterns = params.get("patterns") or []
    if (params.get("mode") or "keywords") == "regex":
        hits = []
        for p in patterns:
            try:
                if re.search(p, text or "", re.IGNORECASE):
                    hits.append(p)
            except re.error:
                continue
        return hits
    return _find_phrases(text, patterns)


def _custom_refusal(rule: Dict[str, Any], default: str) -> str:
    own = (_params(rule).get("message") or "").strip()
    if own:
        return f"Blocked by rule '{rule.get('name')}': {own}"
    return default


def summary_lines(rules: Iterable[Dict[str, Any]]) -> str:
    lines = [f"- {r.get('name')}: {r.get('summary') or r.get('description') or ''} ({r.get('enforcement')})"
             for r in (rules or [])]
    return "\n".join(lines) if lines else "None."


# --------------------------------------------------------------------------- agent creation
def _merge_moderation(guardrails: Optional[Dict[str, Any]], categories: Iterable[str], threshold: float) -> Dict[str, Any]:
    g = json.loads(json.dumps(guardrails or {}))
    v1_only = "moderation_llm_v1" in g and "moderation_llm_v2" not in g
    key = "moderation_llm_v1" if v1_only else "moderation_llm_v2"
    block = g.setdefault(key, {})
    current = dict(block.get("custom_category_thresholds") or {})
    for cat in categories or []:
        if v1_only:
            if cat == "jailbreaking":
                continue
            if cat in ("dangerous", "criminal"):
                cat = "dangerous_and_criminal_content"
        old = current.get(cat)
        current[cat] = min(float(old), threshold) if isinstance(old, (int, float)) else threshold
    block["custom_category_thresholds"] = current
    block["action"] = "block"
    g["block_on_error"] = True
    return g


def check_agent_config(config: Dict[str, Any], rules: Iterable[Dict[str, Any]],
                       mode: str = "manual") -> Tuple[Dict[str, Any], List[Outcome]]:
    cfg = dict(config or {})
    cfg["tools"] = list(cfg.get("tools") or [])
    cfg["connectors"] = list(cfg.get("connectors") or [])
    outcomes: List[Outcome] = []
    pipeline = mode == "pipeline"
    for rule in rules or []:
        if not rule.get("enabled", True):
            continue

        @_safe
        def one(rule: Dict[str, Any] = rule) -> Optional[Outcome]:
            t, p, enf = rule.get("type"), _params(rule), rule.get("enforcement")
            if t == "content_moderation":
                threshold = STRICTNESS.get(p.get("strictness") or "balanced", 0.7)
                cfg["guardrails"] = _merge_moderation(cfg.get("guardrails"), p.get("categories") or [], threshold)
                return _outcome(rule, "creation", "applied",
                                f"Safety screening added ({', '.join(p.get('categories') or [])}).")
            if t == "blocked_tools":
                blocked = set(p.get("tools") or [])
                hit = [x for x in cfg["tools"] if x in blocked]
                if not hit:
                    return _outcome(rule, "creation", "passed")
                if enf == "fix" or pipeline:
                    cfg["tools"] = [x for x in cfg["tools"] if x not in blocked]
                    return _outcome(rule, "creation", "fixed", f"Removed blocked tool(s): {', '.join(hit)}.",
                                    {"removed": hit})
                return _outcome(rule, "creation", "blocked", f"Blocked tool(s): {', '.join(hit)}.", {"tools": hit})
            if t == "approved_connectors":
                allowed = set(p.get("connectors") or [])
                hit = [c for c in cfg["connectors"] if c not in allowed]
                if not hit:
                    return _outcome(rule, "creation", "passed")
                if enf == "fix" or pipeline:
                    cfg["connectors"] = [c for c in cfg["connectors"] if c in allowed]
                    return _outcome(rule, "creation", "fixed", f"Detached connector(s): {', '.join(hit)}.",
                                    {"removed": hit})
                return _outcome(rule, "creation", "blocked", f"Connector(s) not approved: {', '.join(hit)}.")
            if t == "approved_models":
                models = [m for m in (p.get("models") or []) if m]
                model = cfg.get("model")
                try:
                    from app.config import settings

                    aliases = getattr(settings, "MODEL_ALIASES", {}) or {}
                    model = aliases.get(model, model)
                except Exception:  # noqa: BLE001
                    pass
                if not models or model in models:
                    return _outcome(rule, "creation", "passed")
                if pipeline or enf == "fix":
                    cfg["model"] = models[0]
                    return _outcome(rule, "creation", "fixed", f"Switched from {model} to the approved {models[0]}.")
                return _outcome(rule, "creation", "blocked",
                                f"The model {model} is not approved. Use one of: {', '.join(models)}.")
            if t == "instruction_quality":
                need = int(p.get("min_chars") or 200)
                have = len((cfg.get("instructions") or "").strip())
                if have >= need:
                    return _outcome(rule, "creation", "passed")
                msg = f"The instructions have {have} characters; at least {need} are expected."
                if enf == "block" and not pipeline:
                    return _outcome(rule, "creation", "blocked", msg)
                return _outcome(rule, "creation", "warned", msg)
            checkpoints = ", ".join(rule.get("checkpoints") or []) or "at run time"
            return _outcome(rule, "creation", "applied", f"In force — checked {checkpoints}.")

        res = one()
        if res:
            outcomes.append(res)
    return cfg, outcomes


def blocking(outcomes: Iterable[Outcome]) -> List[Outcome]:
    return [o for o in (outcomes or []) if o.get("outcome") == "blocked"]


# --------------------------------------------------------------------------- agent runtime
def check_message(text: str, rules: Iterable[Dict[str, Any]]) -> Tuple[List[Outcome], Optional[str]]:
    outcomes: List[Outcome] = []
    refusal: Optional[str] = None
    for rule in _of_type(rules, "blocked_phrases", "agent_custom_pattern"):
        @_safe
        def one(rule: Dict[str, Any] = rule) -> Optional[Outcome]:
            p = _params(rule)
            if (p.get("check_on") or "message") not in ("message", "both"):
                return None
            hits = _find_phrases(text, p.get("phrases") or []) if rule["type"] == "blocked_phrases" \
                else _pattern_hits(text, p)
            if not hits:
                return _outcome(rule, "message", "passed")
            if rule.get("enforcement") == "block":
                return _outcome(rule, "message", "blocked", "The message contains a blocked phrase.", {"hits": hits})
            return _outcome(rule, "message", "warned", "The message contains a flagged phrase.", {"hits": hits})

        res = one()
        if res:
            outcomes.append(res)
            if res["outcome"] == "blocked" and refusal is None:
                refusal = _custom_refusal(rule, f"Blocked by rule '{rule.get('name')}': the message contains a "
                                                f"blocked phrase.")
    return outcomes, refusal


_SQL_WRITE = re.compile(r"\b(insert|update|delete|merge|upsert|replace|create|alter|drop|truncate|grant|revoke|"
                        r"rename|comment|copy|call|exec|execute|vacuum|attach|detach|pragma|lock)\b", re.I)


def _sql_is_read_only(query: str) -> bool:
    statements = [s.strip() for s in re.sub(r"--[^\n]*|/\*.*?\*/", " ", query or "", flags=re.S).split(";")]
    statements = [s for s in statements if s]
    if not statements:
        return True
    for s in statements:
        if not re.match(r"^(select|with|explain)\b", s, re.I):
            return False
        if _SQL_WRITE.search(s):
            return False
    return True


def check_tool_call(tool_name: str, arguments: Any, rules: Iterable[Dict[str, Any]]) -> Tuple[List[Outcome], Optional[str]]:
    outcomes: List[Outcome] = []
    refusal: Optional[str] = None
    for rule in _of_type(rules, "database_read_only", "blocked_tools"):
        @_safe
        def one(rule: Dict[str, Any] = rule) -> Optional[Outcome]:
            if rule["type"] == "database_read_only":
                if tool_name != "execute_sql_query":
                    return None
                args = arguments if isinstance(arguments, dict) else {}
                if isinstance(arguments, str):
                    try:
                        args = json.loads(arguments)
                    except ValueError:
                        args = {"query": arguments}
                query = args.get("query") or args.get("sql") or ""
                if _sql_is_read_only(query):
                    return _outcome(rule, "tool_call", "passed")
                return _outcome(rule, "tool_call", "blocked", "Only SELECT queries are allowed.",
                                {"tool": tool_name})
            blocked = set(_params(rule).get("tools") or [])
            if tool_name in blocked:
                return _outcome(rule, "tool_call", "blocked", f"The tool '{tool_name}' may not be used.")
            return None

        res = one()
        if res:
            outcomes.append(res)
            if res["outcome"] == "blocked" and refusal is None:
                if rule["type"] == "database_read_only":
                    refusal = (f"Blocked by rule '{rule.get('name')}': only SELECT queries are allowed. Answer without "
                               f"changing any data.")
                else:
                    refusal = f"Blocked by rule '{rule.get('name')}': the tool '{tool_name}' may not be used."
    return outcomes, refusal


def answer_rules(rules: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = _of_type(rules, "pii_redaction", "json_answers", "answer_length")
    for r in _of_type(rules, "blocked_phrases", "agent_custom_pattern"):
        if (_params(r).get("check_on") or "message") in ("answer", "both"):
            out.append(r)
    return out


def check_answer(text: str, rules: Iterable[Dict[str, Any]]) -> Tuple[str, List[Outcome], Optional[str]]:
    outcomes: List[Outcome] = []
    refusal: Optional[str] = None
    text = text if isinstance(text, str) else ("" if text is None else str(text))
    ordered = (_of_type(rules, "blocked_phrases") + _of_type(rules, "agent_custom_pattern")
               + _of_type(rules, "pii_redaction") + _of_type(rules, "json_answers") + _of_type(rules, "answer_length"))
    for rule in ordered:
        state = {"text": text}

        @_safe
        def one(rule: Dict[str, Any] = rule) -> Optional[Outcome]:
            t, p, enf = rule["type"], _params(rule), rule.get("enforcement")
            cur = state["text"]
            if t in ("blocked_phrases", "agent_custom_pattern"):
                if (p.get("check_on") or "message") not in ("answer", "both"):
                    return None
                hits = _find_phrases(cur, p.get("phrases") or []) if t == "blocked_phrases" else _pattern_hits(cur, p)
                if not hits:
                    return _outcome(rule, "answer", "passed")
                if enf == "block":
                    return _outcome(rule, "answer", "blocked", "The answer contains a blocked phrase.", {"hits": hits})
                return _outcome(rule, "answer", "warned", "The answer contains a flagged phrase.", {"hits": hits})
            if t == "pii_redaction":
                redacted, counts = redact(cur, p.get("types") or None)
                if not counts:
                    return _outcome(rule, "answer", "passed")
                found = ", ".join(f"{n} {k}" for k, n in counts.items())
                if enf == "fix":
                    state["text"] = redacted
                    return _outcome(rule, "answer", "fixed", f"Masked {found}.", {"counts": counts})
                if enf == "block":
                    return _outcome(rule, "answer", "blocked", f"The answer contains personal data ({found}).",
                                    {"counts": counts})
                return _outcome(rule, "answer", "warned", f"The answer contains personal data ({found}).",
                                {"counts": counts})
            if t == "json_answers":
                problem = None
                try:
                    data = json.loads(cur)
                    missing = [k for k in (p.get("required_keys") or []) if not isinstance(data, dict) or k not in data]
                    if missing:
                        problem = f"The JSON answer lacks the key(s) {', '.join(missing)}."
                except ValueError:
                    problem = "The answer is not valid JSON."
                if problem is None:
                    return _outcome(rule, "answer", "passed")
                return _outcome(rule, "answer", "blocked" if enf == "block" else "warned", problem)
            if t == "answer_length":
                limit = int(p.get("max_chars") or 4000)
                if len(cur) <= limit:
                    return _outcome(rule, "answer", "passed")
                if enf == "fix":
                    state["text"] = cur[:limit].rstrip() + "…"
                    return _outcome(rule, "answer", "fixed", f"Cut to {limit} characters.")
                return _outcome(rule, "answer", "blocked" if enf == "block" else "warned",
                                f"The answer has {len(cur)} characters; the limit is {limit}.")
            return None

        res = one()
        text = state["text"]
        if res:
            outcomes.append(res)
            if res["outcome"] == "blocked" and refusal is None:
                refusal = _custom_refusal(rule, f"The answer was withheld by rule '{rule.get('name')}': "
                                                f"{res['message']}")
    return text, outcomes, refusal


def tool_round_limit(rules: Iterable[Dict[str, Any]], default: int) -> int:
    limits = [int(_params(r).get("max_rounds") or default) for r in _of_type(rules, "tool_call_limit")]
    return min([default] + limits) if limits else default


def tool_limit_outcomes(rules: Iterable[Dict[str, Any]], rounds_used: int, hit_limit: bool) -> List[Outcome]:
    out = []
    for r in _of_type(rules, "tool_call_limit"):
        if hit_limit:
            out.append(_outcome(r, "run", "blocked" if r.get("enforcement") == "block" else "warned",
                                f"Stopped after {rounds_used} tool round(s); answered with what it had."))
        else:
            out.append(_outcome(r, "run", "passed", detail={"rounds": rounds_used}))
    return out


# --------------------------------------------------------------------------- workflow structure
def _issue(rule: Dict[str, Any], message: str, step_id: Optional[str] = None, field: Optional[str] = None,
           severity: Optional[str] = None):
    from app.services.workflow_engine.models import ValidationIssue

    sev = severity or ("error" if rule.get("enforcement") == "block" else "warning")
    return ValidationIssue(severity=sev, code=f"rule.{rule.get('type')}", message=f"{rule.get('name')}: {message}",
                           step_id=step_id, field=field)


def _steps(definition: Any) -> List[Any]:
    steps = getattr(definition, "steps", None)
    if steps is None and isinstance(definition, dict):
        steps = definition.get("steps")
    return list(steps or [])


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _agent_of(step: Any) -> Optional[str]:
    """A step's agent: top-level ``agent_id`` (plain dicts) or ``config.agent_id`` (WorkflowStep)."""
    return _get(step, "agent_id") or (_get(step, "config") or {}).get("agent_id")


def _direct_predecessors(definition: Any) -> Dict[str, Set[str]]:
    """Each step's direct predecessors, read from the graph: next steps, condition branches and
    parallel groups (members share the predecessors of the member their parent names). A plain
    ``depends_on`` list is honoured too."""
    steps = _steps(definition)
    ids = {_get(s, "id") for s in steps}
    preds: Dict[str, Set[str]] = {sid: set() for sid in ids}
    for s in steps:
        sid = _get(s, "id")
        preds[sid] |= {d for d in (_get(s, "depends_on") or []) if d in ids and d != sid}
        cfg = _get(s, "config") or {}
        for n in list(_get(s, "next_steps") or []) + [cfg.get("true_step"), cfg.get("false_step")]:
            if n and n in preds and n != sid:
                preds[n].add(sid)
    groups: Dict[str, Set[str]] = {}
    for s in steps:
        g = _get(s, "parallel_group")
        if g:
            groups.setdefault(g, set()).add(_get(s, "id"))
    for members in groups.values():
        shared = set().union(*(preds[m] for m in members)) - members
        for m in members:
            preds[m] |= shared
    return preds


def _upstream_of(definition: Any) -> Dict[str, Set[str]]:
    deps = _direct_predecessors(definition)
    memo: Dict[str, Set[str]] = {}

    def walk(sid: str, seen: Set[str]) -> Set[str]:
        if sid in memo:
            return memo[sid]
        out: Set[str] = set()
        for d in deps.get(sid, set()):
            if d in seen:
                continue
            out.add(d)
            out |= walk(d, seen | {d})
        memo[sid] = out
        return out

    return {sid: walk(sid, {sid}) for sid in deps}


def _annotations(subject_type: str, subject_id: Optional[str]) -> Dict[str, List[str]]:
    if not subject_id:
        return {}
    try:
        from app.catalog import store as cstore

        return cstore.annotations_for(subject_type, subject_id) or {}
    except Exception:  # noqa: BLE001
        return {}


def _annotation_sources(subject_type: str, subject_id: str) -> Dict[str, str]:
    try:
        from app.catalog import store as cstore

        return cstore.annotation_sources(subject_type, subject_id) or {}
    except Exception:  # noqa: BLE001
        return {}


def _covers(required: str, provided: Iterable[str]) -> bool:
    try:
        from app.catalog.vocab import capability_covers

        return any(capability_covers(required, p) for p in provided)
    except Exception:  # noqa: BLE001
        return any(required == p or required.startswith(p + ".") for p in provided)


def _supplied_by_workflow(definition: Any, step_id: str, upstream: Set[str]) -> Set[str]:
    supplied: Set[str] = set()
    by_id = {_get(s, "id"): s for s in _steps(definition)}
    step = by_id.get(step_id)
    text = json.dumps(_get(step, "config") or {}, default=str) + str(_get(step, "prompt") or "")
    if re.search(r"\{\{[^}]+\}\}|\{[A-Za-z_][\w.\[\]]*\}", text):
        supplied.add("capability.retrieval")
    for uid in upstream:
        u = by_id.get(uid)
        if u is None:
            continue
        t = _get(u, "type") or ""
        utype = str(getattr(t, "value", t))  # StepType is a str Enum: compare its value
        if utype in ("tool", "activity"):
            supplied.add("capability.computation")
            if uid in text:
                supplied.add("capability.retrieval")
        elif utype == "connector":
            supplied.add("capability.integration.read")
    return supplied


def _capability_coverage(rule, definition, agents_by_id, connectors_by_id, upstream) -> List[Any]:
    issues = []
    for s in _steps(definition):
        agent_id = _agent_of(s)
        if not agent_id:
            continue
        ann = _annotations("agent", agent_id)
        required = [c for c in ann.get("requires_capability", []) if not c.startswith("capability.reasoning")]
        if not required:
            continue
        sources = _annotation_sources("agent", agent_id)
        provided: Set[str] = set(ann.get("provides_capability", []))
        agent = agents_by_id.get(agent_id) or {}
        for cid in _get(agent, "connectors") or _get(agent, "connector_ids") or []:
            cid = cid.get("id") if isinstance(cid, dict) else cid
            provided |= set(_annotations("connector", cid).get("provides_capability", []))
        for tool in _get(agent, "tools") or []:
            name = tool.get("function", {}).get("name") if isinstance(tool, dict) else tool
            if name:
                provided |= set(_annotations("tool", name).get("provides_capability", []))
        provided |= _supplied_by_workflow(definition, _get(s, "id"), upstream.get(_get(s, "id"), set()))
        for req in required:
            if _covers(req, provided):
                continue
            inferred = sources.get(req) in ("inferred", "llm", "derived")
            sev = "error" if rule.get("enforcement") == "block" and not inferred else "warning"
            issues.append(_issue(rule, f"step '{_get(s, 'id')}' needs {req}, which neither its agent nor an earlier "
                                       f"step provides.", _get(s, "id"), "agent_id", sev))
    return issues


def _data_classes_in_path(definition: Any, upstream: Dict[str, Set[str]]) -> Dict[str, Set[str]]:
    own: Dict[str, Set[str]] = {}
    for s in _steps(definition):
        classes = set((_get(s, "config") or {}).get("data_classes") or [])
        if _agent_of(s):
            classes |= set(_annotations("agent", _agent_of(s)).get("handles_data_class", []))
        own[_get(s, "id")] = {c.split(".", 1)[-1] for c in classes}
    return {sid: own.get(sid, set()).union(*[own.get(u, set()) for u in ups]) for sid, ups in upstream.items()}


def _egresses(connector_id: Optional[str]) -> bool:
    if not connector_id:
        return False
    targets = _annotations("connector", connector_id).get("egresses_to", [])
    return any(t.split(".", 1)[-1] not in ("internal",) for t in targets)


def _sensitive_data_internal(rule, definition, upstream) -> List[Any]:
    restricted = set(_params(rule).get("data_classes") or ["pii", "financial"])
    classes = _data_classes_in_path(definition, upstream)
    issues = []
    for s in _steps(definition):
        if str(getattr(_get(s, "type"), "value", _get(s, "type"))) != "connector":
            continue
        cid = _get(s, "connector_id") or (_get(s, "config") or {}).get("connector_id")
        hit = classes.get(_get(s, "id"), set()) & restricted
        if hit and _egresses(cid):
            issues.append(_issue(rule, f"step '{_get(s, 'id')}' would send {', '.join(sorted(hit))} data to the "
                                       f"external connector '{cid}'.", _get(s, "id"), "connector_id"))
    return issues


def _screen_input_first(rule, definition) -> List[Any]:
    steps = _steps(definition)
    preds = _direct_predecessors(definition)
    entries = [s for s in steps if not preds.get(_get(s, "id"))]
    want = _params(rule).get("required_tier") or "foundation"
    issues = []
    for s in entries:
        agent_id = _agent_of(s)
        if not agent_id:
            continue
        try:
            from app.catalog import store as cstore

            tier = cstore.tier_for_agent(agent_id)
        except Exception:  # noqa: BLE001
            tier = None
        if not tier:
            continue  # untagged agents are skipped
        if tier != want:
            issues.append(_issue(rule, f"the entry step '{_get(s, 'id')}' uses a {tier} agent; a {want} agent should "
                                       f"screen the input first.", _get(s, "id"), "agent_id"))
    return issues


def _documents_match_domain(rule, definition, agents_by_id) -> List[Any]:
    issues = []
    try:
        from app.catalog import store as cstore
    except Exception:  # noqa: BLE001
        return issues
    for s in _steps(definition):
        agent_id = _agent_of(s)
        if not agent_id:
            continue
        agent = agents_by_id.get(agent_id) or {}
        libs = _get(agent, "document_library_ids") or _get(agent, "library_ids") or []
        if not libs:
            continue
        domains = set(_annotations("agent", agent_id).get("serves_domain", []))
        if not domains:
            continue
        hierarchy: Set[str] = set()
        for d in domains:
            hierarchy |= set(cstore.expand([d]) if hasattr(cstore, "expand") else [d])
        for lib in libs:
            lib_domains = set(_annotations("library", lib).get("serves_domain", []))
            if lib_domains and not (lib_domains & hierarchy):
                issues.append(_issue(rule, f"the library '{lib}' on step '{_get(s, 'id')}' belongs to another "
                                           f"domain.", _get(s, "id"), "agent_id"))
    return issues


def _step_limit(rule, definition) -> List[Any]:
    limit = int(_params(rule).get("max_steps") or 30)
    n = len(_steps(definition))
    return [_issue(rule, f"the workflow has {n} steps; the limit is {limit}.")] if n > limit else []


def _blocked_connectors(rule, definition, agents_by_id) -> List[Any]:
    blocked = set(_params(rule).get("connectors") or [])
    issues = []
    for s in _steps(definition):
        cid = _get(s, "connector_id") or (_get(s, "config") or {}).get("connector_id")
        if cid and cid in blocked:
            issues.append(_issue(rule, f"step '{_get(s, 'id')}' calls the blocked connector '{cid}'.",
                                 _get(s, "id"), "connector_id"))
        agent = agents_by_id.get(_agent_of(s)) or {}
        for c in _get(agent, "connectors") or []:
            c = c.get("id") if isinstance(c, dict) else c
            if c in blocked:
                issues.append(_issue(rule, f"the agent of step '{_get(s, 'id')}' holds the blocked connector '{c}'.",
                                     _get(s, "id"), "agent_id"))
    return issues


def check_workflow(definition: Any, agents_by_id: Optional[Dict[str, Any]] = None,
                   connectors_by_id: Optional[Dict[str, Any]] = None,
                   rules: Optional[Iterable[Dict[str, Any]]] = None) -> List[Any]:
    agents_by_id = agents_by_id or {}
    connectors_by_id = connectors_by_id or {}
    upstream = _upstream_of(definition)
    issues: List[Any] = []
    for rule in rules or []:
        if not rule.get("enabled", True):
            continue
        t = rule.get("type")
        fn = {
            "capability_coverage": lambda r: _capability_coverage(r, definition, agents_by_id, connectors_by_id, upstream),
            "sensitive_data_internal": lambda r: _sensitive_data_internal(r, definition, upstream),
            "screen_input_first": lambda r: _screen_input_first(r, definition),
            "documents_match_domain": lambda r: _documents_match_domain(r, definition, agents_by_id),
            "step_limit": lambda r: _step_limit(r, definition),
            "blocked_connectors": lambda r: _blocked_connectors(r, definition, agents_by_id),
        }.get(t)
        if fn is None:
            continue
        found = _safe(fn)(rule)
        issues.extend(found or [])
    return issues


def workflow_validation_outcomes(rules: Iterable[Dict[str, Any]], issues: Iterable[Any]) -> List[Outcome]:
    structural = ("capability_coverage", "sensitive_data_internal", "screen_input_first", "documents_match_domain",
                  "step_limit", "blocked_connectors")
    by_type: Dict[str, List[Any]] = {}
    for i in issues or []:
        code = _get(i, "code") or ""
        if code.startswith("rule."):
            by_type.setdefault(code[5:], []).append(i)
    out = []
    for r in _of_type(rules, *structural):
        found = by_type.get(r["type"], [])
        if not found:
            out.append(_outcome(r, "validate", "passed"))
        else:
            errors = [i for i in found if _get(i, "severity") == "error"]
            out.append(_outcome(r, "validate", "blocked" if errors else "warned",
                                "; ".join(_get(i, "message") for i in found)[:2000], {"issues": len(found)}))
    return out


# --------------------------------------------------------------------------- workflow runtime
def _scalars(value: Any) -> List[str]:
    out: List[str] = []
    if isinstance(value, dict):
        for v in value.values():
            out.extend(_scalars(v))
    elif isinstance(value, (list, tuple)):
        for v in value:
            out.extend(_scalars(v))
    elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
        out.append(str(value))
    return out


def check_workflow_input(input_vars: Any, rules: Iterable[Dict[str, Any]]) -> Tuple[List[Outcome], Optional[str]]:
    text = "\n".join(_scalars(input_vars or {}))
    outcomes: List[Outcome] = []
    refusal: Optional[str] = None
    for rule in _of_type(rules, "input_screening"):
        hits = _find_phrases(text, _params(rule).get("phrases") or [])
        if not hits:
            outcomes.append(_outcome(rule, "run_start", "passed"))
            continue
        if rule.get("enforcement") == "block":
            outcomes.append(_outcome(rule, "run_start", "blocked", "The run input contains a blocked phrase.",
                                     {"hits": hits}))
            refusal = refusal or f"Blocked by rule '{rule.get('name')}': the run input contains a blocked phrase."
        else:
            outcomes.append(_outcome(rule, "run_start", "warned", "The run input contains a flagged phrase.",
                                     {"hits": hits}))
    for rule in _of_type(rules, "workflow_custom_pattern"):
        @_safe
        def one(rule: Dict[str, Any] = rule) -> Optional[Outcome]:
            hits = _pattern_hits(text, _params(rule))
            if not hits:
                return _outcome(rule, "run_start", "passed")
            return _outcome(rule, "run_start", "blocked" if rule.get("enforcement") == "block" else "warned",
                            "The run input matches a pattern.", {"hits": hits})

        res = one()
        if res:
            outcomes.append(res)
            if res["outcome"] == "blocked" and refusal is None:
                refusal = _custom_refusal(rule, f"Blocked by rule '{rule.get('name')}': the run input matches a "
                                                f"blocked pattern.")
    return outcomes, refusal


def step_limit(rules: Iterable[Dict[str, Any]], default: int = 50) -> int:
    limits = [int(_params(r).get("max_steps") or default) for r in _of_type(rules, "step_limit")]
    return min([default] + limits)


def agent_step_tool_limit(rules: Iterable[Dict[str, Any]], default: int = 10) -> int:
    limits = [int(_params(r).get("max_rounds") or default) for r in _of_type(rules, "agent_step_tool_limit")]
    return min([default] + limits)


def check_connector_step(step: Any, connector_id: Optional[str],
                         rules: Iterable[Dict[str, Any]]) -> Tuple[List[Outcome], Optional[str]]:
    outcomes: List[Outcome] = []
    refusal: Optional[str] = None
    for rule in _of_type(rules, "blocked_connectors", "sensitive_data_internal"):
        @_safe
        def one(rule: Dict[str, Any] = rule) -> Optional[Outcome]:
            if rule["type"] == "blocked_connectors":
                if connector_id and connector_id in set(_params(rule).get("connectors") or []):
                    return _outcome(rule, "step", "blocked", f"The connector '{connector_id}' may not be used.")
                return _outcome(rule, "step", "passed")
            declared = {str(c).split(".", 1)[-1] for c in ((_get(step, "config") or {}).get("data_classes") or [])}
            hit = declared & set(_params(rule).get("data_classes") or [])
            if hit and _egresses(connector_id):
                return _outcome(rule, "step", "blocked" if rule.get("enforcement") == "block" else "warned",
                                f"The step would send {', '.join(sorted(hit))} data to an external service.")
            return _outcome(rule, "step", "passed")

        res = one()
        if res:
            outcomes.append(res)
            if res["outcome"] == "blocked" and refusal is None:
                refusal = f"Blocked by rule '{rule.get('name')}': {res['message']}"
    return outcomes, refusal


def redact_step_result(text: Any, rules: Iterable[Dict[str, Any]]) -> Any:
    if not isinstance(text, str):
        return text
    for rule in _of_type(rules, "result_redaction"):
        try:
            text, _ = redact(text, _params(rule).get("types") or None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("result redaction skipped: %s", exc)
    return text
