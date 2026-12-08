"""Run one workflow step of each type: agent, tool, connector, condition, transform,
human_review.

Shared by the local DAG engine and the compiled Temporal activities; ``run_step`` is
the single traced entry point both executors call. Every runner returns a
``StepResult`` and never raises.

No module-level imports of ``app.config`` or of anything that touches the
environment: compiled modules import ``run_step`` inside Temporal's determinism
sandbox, and pydantic-settings calling ``Path.expanduser()`` breaks the worker.
Every dependency is imported inside its function.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.services.workflow_engine.models import StepResult, StepType, WorkflowStep

logger = logging.getLogger(__name__)

NATIVE_ATTACHMENTS_KEY = "__native_attachments__"
CONVERSATION_ONLY_AGENTS: set = set()
_agent_name_to_id_cache: Dict[str, str] = {}

_WHOLE_TEMPLATE = re.compile(r"^\s*\{\{\s*([^{}]+?)\s*\}\}\s*$")
_REFERENCE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_FENCED_JSON = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)```", re.S)
_VIOLATED = re.compile(r'"([a-z_]+)"\s*:\s*\{\s*"score"\s*:\s*[0-9.eE+-]+\s*,\s*"violated"\s*:\s*true', re.I)
_BLOCKED_ON = re.compile(r"stopped this step on ((?:'[a-z_]+'(?:, )?)+)")
_EVAL_REF = re.compile(r"\{{2,}([^{}]+)\}{2,}")
_SCHEMA_TYPES = {"string", "number", "integer", "boolean", "object", "array", "null"}
_MISSING = object()

REFLECTION_SYSTEM_PROMPT = (
    "You review the answer a workflow agent produced, before it is passed to the next step.\n"
    "Check it against the REQUEST and every CRITERION: is it correct, complete, consistent with the data in the "
    "request, and in the format the request asks for? Do not judge style.\n"
    "Return JSON only: {\"verdict\": \"pass\" | \"revise\", \"issues\": [\"...\"], \"revised\": \"...\"}.\n"
    "- verdict \"pass\": the answer meets every criterion; leave \"revised\" empty.\n"
    "- verdict \"revise\": list the concrete issues and put the complete corrected answer in \"revised\", in the same "
    "format as the original (keep any JSON block and its field names). Use only facts present in the request or the "
    "answer; never invent figures."
)

GOAL_EVALUATION_PROMPT = (
    "You judge whether a goal-driven workflow agent has achieved its goal.\n"
    "You receive the REQUEST (which states the goal), the CRITERIA for success and the agent's latest ANSWER.\n"
    "Return JSON only: {\"done\": true | false, \"reason\": \"...\", \"remaining\": \"...\"}.\n"
    "- done is true only when every criterion is fully met by the answer itself.\n"
    "- reason: one sentence explaining the judgement.\n"
    "- remaining: when not done, the specific work still missing, written as instructions for the next attempt; "
    "empty when done."
)


# =========================================================================== agents
def _is_agent_uuid(value: Any) -> bool:
    text = str(value or "")
    if text.startswith(("ag:", "ag_")):
        return True
    if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", text):
        return True
    return bool(re.fullmatch(r"[0-9a-fA-F]{24,}", text))


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    try:
        return getattr(obj, key, default)
    except Exception:  # noqa: BLE001
        return default


def _resolve_agent_id(client: Any, name: str) -> str:
    if _is_agent_uuid(name):
        return name
    if name in _agent_name_to_id_cache:
        return _agent_name_to_id_cache[name]
    try:
        agents = client.agents.list(page=0, page_size=100, timeout_ms=15000)
        for a in agents or []:
            if _get(a, "name") == name:
                _agent_name_to_id_cache[name] = _get(a, "id")
                return _agent_name_to_id_cache[name]
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not list agents to resolve '%s': %s", name, exc)
    return _create_stand_in_agent(client, name)


def _create_stand_in_agent(client: Any, name: str) -> str:
    from app.config import settings

    instructions = (f"You are '{name}', a specialist workflow agent. Analyze the input carefully and provide a "
                    "thorough, structured response. If the task involves JSON output, return valid JSON. Always "
                    "provide a complete response — never return empty.")
    model = settings.DEFAULT_AGENT_MODEL
    guardrails: List[Any] = []
    prepared = None
    try:
        from app.rules import apply as rules_apply

        prepared = rules_apply.prepare_agent(model=model, instructions=instructions, tool_keys=[], connector_ids=[],
                                             guardrails=[], selection=None, mode="pipeline")
        model = getattr(prepared, "model", model) or model
        instructions = getattr(prepared, "instructions", instructions) or instructions
        guardrails = list(getattr(prepared, "guardrails", []) or [])
    except Exception as exc:  # noqa: BLE001 - the rules layer is optional for a stand-in
        logger.debug("prepare_agent skipped for stand-in '%s': %s", name, exc)
    try:
        from app.services.agent_service import build_guardrails

        guardrails = build_guardrails(guardrails) if guardrails else []
    except Exception:  # noqa: BLE001
        pass
    agent = client.agents.create(model=model, name=name, instructions=instructions,
                                 description=f"Auto-created workflow agent: {name}", tools=[], guardrails=guardrails)
    agent_id = _get(agent, "id")
    try:
        from app.rules import apply as rules_apply

        if prepared is not None:
            rules_apply.finish_agent(agent_id, prepared, None, default_source="ai")
        annotate = getattr(rules_apply, "annotate_agent", None)
        if annotate:
            annotate(agent_id)
    except Exception:  # noqa: BLE001
        pass
    logger.warning("No agent named '%s' exists; created a stand-in agent %s", name, agent_id)
    _agent_name_to_id_cache[name] = agent_id
    return agent_id


# =========================================================================== messages
def _build_multimodal_messages(query: str, variables: Dict[str, Any]) -> List[Dict[str, Any]]:
    image = variables.get("image_base64")
    url = variables.get("image_url")
    if image or url:
        if image and not str(image).startswith("data:"):
            image = f"data:image/png;base64,{image}"
        return [{"role": "user", "content": [{"type": "text", "text": query},
                                             {"type": "image_url", "image_url": image or url}]}]
    return [{"role": "user", "content": query}]


def _with_native_attachments(client: Any, messages: List[Dict[str, Any]], variables: Dict[str, Any],
                             agent_id: str, refused: Iterable[str] = ()) -> List[Dict[str, Any]]:
    items = variables.get(NATIVE_ATTACHMENTS_KEY) or []
    if not items:
        return messages
    try:
        from app.services import attachments
        from app.services.workflow_engine import agent_call

        prof = agent_call.profile(agent_id, client) or {}
        model = prof.get("model") or ""
        chunks: List[Any] = []
        for att in items:
            chunks += attachments.chunks_for(client, att, model, "agents", force_text=_kind(att) in set(refused))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not attach the run's files: %s", exc)
        return messages
    out = [dict(m) for m in messages]
    last = out[-1]
    content = last.get("content")
    parts = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
    last["content"] = list(parts) + chunks
    return out


def _kind(att: Any) -> str:
    return str(_get(att, "kind") or "")


# =========================================================================== responses
def _first_choice_message(response: Any) -> Any:
    choices = _get(response, "choices")
    if choices:
        first = choices[0]
        msg = _get(first, "message") or _get(first, "delta")
        if msg is not None:
            return msg
        msgs = _get(first, "messages")
        if msgs:
            return msgs[-1]
    msgs = _get(response, "messages")
    if msgs:
        return msgs[-1]
    return None


def _pending_tool_round(response: Any) -> Tuple[Optional[List[Dict[str, Any]]], List[Any]]:
    """A server-run tool transcript that stopped mid-round: (replay, our pending calls)."""
    choices = _get(response, "choices") or []
    msgs = _get(choices[0], "messages") if choices else None
    if not msgs:
        return None, []
    replay: List[Dict[str, Any]] = []
    answered = set()
    for m in msgs:
        role = _get(m, "role")
        if role == "tool":
            answered.add(_get(m, "tool_call_id"))
    pending = []
    for m in msgs:
        role = _get(m, "role")
        entry = {"role": role, "content": _get(m, "content") or ""}
        calls = _get(m, "tool_calls")
        if calls:
            entry["tool_calls"] = [c.model_dump() if hasattr(c, "model_dump") else c for c in calls]
            pending += [c for c in calls if _get(c, "id") not in answered]
        if role == "tool":
            entry["tool_call_id"] = _get(m, "tool_call_id")
            entry["name"] = _get(m, "name")
        replay.append(entry)
    return (replay, pending) if pending else (None, [])


def _finish_reason(response: Any) -> Optional[str]:
    choices = _get(response, "choices")
    return _get(choices[0], "finish_reason") if choices else None


def _message_text(msg: Any) -> str:
    content = _get(msg, "content")
    if isinstance(content, list):
        out = []
        for c in content:
            if isinstance(c, str):
                out.append(c)
            elif _get(c, "type") in (None, "text"):
                out.append(str(_get(c, "text") or ""))
        return "".join(out)
    return str(content or "")


def _message_tool_calls(msg: Any) -> List[Any]:
    return list(_get(msg, "tool_calls") or [])


def _parse_tool_call(tc: Any, round_: int) -> Optional[Tuple[str, str, str, Dict[str, Any]]]:
    fn = _get(tc, "function") or tc
    name = _get(fn, "name")
    if not name:
        return None
    raw = _get(fn, "arguments")
    if isinstance(raw, dict):
        args, raw_text = raw, json.dumps(raw)
    else:
        raw_text = str(raw or "{}")
        try:
            args = json.loads(raw_text) if raw_text.strip() else {}
        except ValueError:
            args = {}
        if not isinstance(args, dict):
            args = {"value": args}
    call_id = _get(tc, "id") or f"tc_{round_}_{name}"
    return call_id, name, raw_text, args


# =========================================================================== references
def _as_data(value: Any, lenient: bool = False) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text[:1] in "{[":
        try:
            return json.loads(text)
        except ValueError:
            pass
    m = _FENCED_JSON.search(text)
    if m:
        try:
            return json.loads(m.group(1).strip())
        except ValueError:
            pass
    if lenient:
        from app.services.workflow_engine.output_contracts import extract_json_object

        obj = extract_json_object(text)
        if obj is not None:
            return obj
    return value


def _unwrap(value: Any) -> Any:
    for _ in range(4):
        if isinstance(value, dict) and value.get("status") == "success" and "data" in value:
            value = value["data"]
            continue
        if (isinstance(value, dict) and "value" in value and set(value.keys()) <= {"type", "description", "value"}
                and isinstance(value.get("type"), str) and value["type"] in _SCHEMA_TYPES):
            value = value["value"]
            continue
        break
    return value


def _split_path(path: str) -> List[Any]:
    parts: List[Any] = []
    for chunk in path.strip().split("."):
        m = re.match(r"^([^\[]*)((?:\[\d+\])*)$", chunk.strip())
        if not m:
            parts.append(chunk.strip())
            continue
        if m.group(1):
            parts.append(m.group(1))
        parts += [int(i) for i in re.findall(r"\[(\d+)\]", m.group(2))]
    return parts


def _lookup(path: str, variables: Dict[str, Any]) -> Any:
    from app.services.workflow_engine.output_contracts import MISSING, find_field

    parts = _split_path(path)
    if not parts:
        return _MISSING
    head = parts[0]
    if head not in variables:
        if head == "input" and len(parts) > 1 and parts[1] in variables:
            parts = parts[1:]
            head = parts[0]
        else:
            return _MISSING
    value = variables[head]
    for part in parts[1:]:
        value = _unwrap(_as_data(value, lenient=True))
        if isinstance(part, int):
            if isinstance(value, list) and -len(value) <= part < len(value):
                value = value[part]
                continue
            return _MISSING
        if isinstance(value, dict):
            if part in value:
                value = value[part]
                continue
            found = find_field(value, part)
            if found is MISSING:
                return _MISSING
            value = found
            continue
        if isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
            continue
        return _MISSING
    return value


def _filter_value(value: Any, flt: str) -> Any:
    flt = flt.strip()
    m = re.match(r"^([a-z_]+)\s*(?:\((.*)\))?$", flt)
    if not m:
        return value
    name, arg = m.group(1), m.group(2)
    try:
        if name == "default":
            if value is _MISSING or value is None or value == "":
                return _as_data(arg.strip().strip("'\"")) if arg is not None else ""
            return value
        if value is _MISSING:
            return value
        if name == "abs":
            return abs(float(value))
        if name == "round":
            n = int(arg) if arg not in (None, "") else 0
            r = round(float(value), n)
            return int(r) if n == 0 else r
        if name == "int":
            return int(float(value))
        if name == "float":
            return float(value)
        if name in ("upper", "lower", "title", "capitalize"):
            return getattr(str(value), name)()
        if name == "trim":
            return str(value).strip()
        if name in ("length", "count"):
            return len(_as_data(value))
        if name == "json":
            return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return value
    return value


def lookup_filtered(expr: str, variables: Dict[str, Any]) -> Any:
    parts = expr.split("|")
    value = _lookup(parts[0].strip(), variables)
    for flt in parts[1:]:
        value = _filter_value(value, flt)
    return value


def _render(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return "" if value is None else str(value)


def substitute_double_brackets(text: Any, variables: Dict[str, Any], missing: Optional[List[str]] = None,
                               mark_missing: bool = False) -> Any:
    if not isinstance(text, str):
        return text

    def repl(m: "re.Match") -> str:
        key = m.group(1).strip()
        value = lookup_filtered(key, variables)
        if value is _MISSING:
            if missing is not None:
                missing.append(key)
            if mark_missing:
                return f"[not available: '{key}' was not produced by an earlier step]"
            return m.group(0)
        return _render(value)

    return _REFERENCE.sub(repl, text)


class SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


# =========================================================================== typed arguments
def _resolve_value(value: Any, variables: Dict[str, Any], missing: List[str]) -> Any:
    if isinstance(value, str):
        m = _WHOLE_TEMPLATE.match(value)
        if m:
            got = lookup_filtered(m.group(1).strip(), variables)
            if got is _MISSING:
                missing.append(m.group(1).strip())
                return value
            return _unwrap(_as_data(got)) if isinstance(got, str) else _unwrap(got)
        return substitute_double_brackets(value, variables, missing)
    if isinstance(value, dict):
        return {k: _resolve_value(v, variables, missing) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_value(v, variables, missing) for v in value]
    return value


def _coerce(value: Any, expected_type: Optional[str]) -> Any:
    if not expected_type:
        return value
    if expected_type in ("object", "array"):
        value = _unwrap(_as_data(value, lenient=True))
        if expected_type == "array" and isinstance(value, dict) and len(value) == 1:
            inner = next(iter(value.values()))
            if isinstance(inner, list):
                return inner
        return value
    if expected_type == "string":
        if isinstance(value, dict) and len(value) == 1 and isinstance(next(iter(value.values())), str):
            return next(iter(value.values()))
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str)
        return value
    if expected_type in ("number", "integer", "boolean"):
        if isinstance(value, dict) and len(value) == 1:
            value = next(iter(value.values()))
        if expected_type == "boolean":
            if isinstance(value, bool):
                return value
            if isinstance(value, str) and value.strip().lower() in ("true", "false"):
                return value.strip().lower() == "true"
            if isinstance(value, (int, float)):
                return bool(value)
            return value
        if isinstance(value, bool):
            return value
        number: Any = value
        if isinstance(value, str):
            text = re.sub(r"^[£$€]", "", value.strip().replace(",", ""))
            try:
                number = float(text)
            except ValueError:
                return value
        if isinstance(number, (int, float)):
            if expected_type == "integer":
                return int(number) if float(number).is_integer() else value
            return int(number) if isinstance(number, float) and number.is_integer() and isinstance(value, int) else number
        return value
    return value


def _resolve_arguments(template: Any, variables: Dict[str, Any],
                       param_types: Optional[Dict[str, str]] = None) -> Tuple[Dict[str, Any], List[str]]:
    missing: List[str] = []
    args = _resolve_value(template or {}, variables, missing)
    if not isinstance(args, dict):
        args = {"input": args}
    for key, expected in (param_types or {}).items():
        if key in args:
            args[key] = _coerce(args[key], expected)
    return args, missing


def _produced_fields_hint(missing: List[str], variables: Dict[str, Any]) -> str:
    hints = []
    seen = set()
    for ref in missing:
        head = _split_path(ref)[0] if _split_path(ref) else ref
        m = re.match(r"^step_(.+)_output$", str(head))
        if not m or head in seen:
            continue
        seen.add(head)
        sid = m.group(1)
        if head not in variables:
            hints.append(f"'{sid}' has not run")
            continue
        value = _unwrap(_as_data(variables[head], lenient=True))
        if isinstance(value, dict):
            hints.append(f"'{sid}' has: {', '.join(list(value.keys())[:20])}")
        else:
            hints.append(f"'{sid}' is {type(value).__name__}, not an object: '{str(value)[:80]}'")
    return ("; ".join(hints)) if hints else ""


def _wrapped_collection(value: Any) -> Any:
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict):
        value = value[0]
    if not isinstance(value, dict):
        return _MISSING
    non_scalar = [(k, v) for k, v in value.items() if isinstance(v, (dict, list))]
    if len(non_scalar) != 1:
        return _MISSING
    _, inner = non_scalar[0]
    if isinstance(inner, list) and inner and all(isinstance(i, dict) for i in inner):
        return inner
    return _MISSING


def _unwrapped_arguments(args: Dict[str, Any], param_types: Dict[str, str]) -> Optional[Dict[str, Any]]:
    changed = False
    out = dict(args)
    for key, expected in param_types.items():
        if expected != "array" or key not in out:
            continue
        inner = _wrapped_collection(out[key])
        if inner is not _MISSING:
            out[key] = inner
            changed = True
    return out if changed else None


# =========================================================================== tool schemas
async def _tool_parameters(name: str) -> Optional[Dict[str, Any]]:
    from app.services import tool_registry

    def from_registry() -> Optional[Dict[str, Any]]:
        spec = tool_registry.ALL_TOOLS.get(name)
        if not spec:
            return None
        fn = spec.get("function") if isinstance(spec, dict) else _get(spec, "function")
        return _get(fn, "parameters") if fn else None

    params = from_registry()
    if params:
        return params
    if name.startswith("dbq_"):
        try:
            from app.db_connections import queries

            spec = await asyncio.to_thread(queries.tool_spec, name)
            fn = (spec or {}).get("function") or {}
            if fn.get("parameters"):
                return fn["parameters"]
        except Exception as exc:  # noqa: BLE001
            logger.debug("query activity spec for %s: %s", name, exc)
    try:
        await tool_registry.refresh_dynamic_tools()
    except Exception as exc:  # noqa: BLE001
        logger.debug("refresh_dynamic_tools: %s", exc)
    return from_registry()


def _param_types(params: Optional[Dict[str, Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key, schema in ((params or {}).get("properties") or {}).items():
        if not isinstance(schema, dict):
            continue
        t = schema.get("type")
        if isinstance(t, list):
            t = next((x for x in t if x != "null"), None)
        if t is None and "properties" in schema:
            t = "object"
        if isinstance(t, str):
            out[key] = t
    return out


async def _tool_param_types(name: str) -> Dict[str, str]:
    return _param_types(await _tool_parameters(name))


def _envelope_error(value: Any) -> Optional[str]:
    value = _as_data(value)
    if isinstance(value, dict) and str(value.get("status", "")).lower() in ("error", "failed"):
        err = value.get("error") if isinstance(value.get("error"), dict) else {}
        etype = err.get("type") or value.get("error_type") or "Error"
        message = err.get("message") or value.get("message") or (value.get("error") if isinstance(value.get("error"), str) else "") or "failed"
        detail = err.get("detail") or value.get("detail") or ""
        text = f"{etype}: {message}"
        if detail:
            text += f" — {str(detail)[:400]}"
        return text
    return None


# =========================================================================== legacy helpers
class DotDict(dict):
    def __getattr__(self, item: str) -> Any:
        try:
            value = self[item]
        except KeyError as exc:
            raise AttributeError(item) from exc
        return DotDict(value) if isinstance(value, dict) else value


def _execute_tool_via_service(name: str, args: Dict[str, Any]) -> Any:
    """Legacy: a sync POST to the Tool Service. Nothing in this file calls it."""
    import httpx

    from app.config import settings

    resp = httpx.post(f"{settings.TOOL_SERVICE_URL}/execute/{name}", json={"arguments": args}, timeout=30)
    resp.raise_for_status()
    return resp.json()


async def _agent_complete_with_backoff(client: Any, agent_id: str, messages: List[Dict[str, Any]], step_id: str,
                                       base_kwargs: Dict[str, Any], trace: Optional[Dict[str, Any]] = None) -> Any:
    from app.services.workflow_engine import agent_call

    return await agent_call.complete(client, agent_id, messages, step_id, extra=base_kwargs, trace=trace)


def input_records_block(records: Any, variables: Dict[str, Any], missing: Optional[List[str]] = None) -> str:
    if not isinstance(records, dict) or not records:
        return ""
    resolved: Dict[str, Any] = {}
    absent = []
    for name, expr in records.items():
        m = _WHOLE_TEMPLATE.match(str(expr or ""))
        value = lookup_filtered(m.group(1).strip(), variables) if m else _MISSING
        if value is _MISSING:
            absent.append(f"{name} ({expr})")
            if missing is not None:
                missing.append(str(expr))
            continue
        resolved[name] = _unwrap(_as_data(value))
    if not resolved and not absent:
        return ""
    body = json.dumps(resolved, indent=2, ensure_ascii=False, default=str)
    if len(body) > 60000:
        body = body[:60000] + "\n… [truncated]"
    block = ("\n\n## Input records (complete — as produced by the earlier steps; use these values exactly)\n"
             f"```json\n{body}\n```")
    if absent:
        block += "\nNot available: " + ", ".join(absent)
    return block


# =========================================================================== reflection
async def _decide_json(client: Any, model: str, system: str, user: str) -> Dict[str, Any]:
    from app.core.decision import decide

    # core.decision.decide is async: awaited here, never run in a thread.
    text = await decide(client, model, system, user, phase="reflection", temperature=0.0)
    from app.services.workflow_engine.output_contracts import extract_json_object

    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        data = extract_json_object(text) or {}
    return data if isinstance(data, dict) else {}


async def reflect(client: Any, step_id: str, request: str, answer: str, criteria: Optional[List[str]] = None,
                  max_passes: int = 1) -> Dict[str, Any]:
    from app.config import settings

    passes = max(1, min(3, int(max_passes or 1)))
    crit = "\n".join(f"- {c}" for c in (criteria or [])) or "- Correct, complete and supported by the request"
    current = answer
    result: Dict[str, Any] = {"verdict": "pass", "passes": 0, "answer": answer}
    try:
        for i in range(passes):
            user = (f"REQUEST:\n{(request or '')[:6000]}\n\nCRITERIA:\n{crit}\n\nANSWER:\n{(current or '')[:12000]}")
            data = await _decide_json(client, settings.REFLECTION_MODEL, REFLECTION_SYSTEM_PROMPT, user)
            verdict = str(data.get("verdict") or "pass").lower()
            result.update(passes=i + 1, verdict=verdict, issues=data.get("issues") or [])
            if verdict != "revise" or not str(data.get("revised") or "").strip():
                break
            current = str(data["revised"])
            result["answer"] = current
            result["revised"] = True
    except Exception as exc:  # noqa: BLE001 - reflection never fails a step
        logger.info("step %s: reflection skipped: %s", step_id, exc)
        return {"verdict": "skipped", "answer": answer, "error": str(exc)}
    return result


# =========================================================================== human review
def _sampled_out(config: Dict[str, Any]) -> bool:
    rate = config.get("sample_rate")
    if rate is None:
        return False
    try:
        rate = float(rate)
    except (TypeError, ValueError):
        return False
    return random.random() >= rate


def _review_payload(step: WorkflowStep, variables: Dict[str, Any]) -> Any:
    cfg = step.config or {}
    target = cfg.get("review_of")
    if target and f"step_{target}_output" in variables:
        return variables[f"step_{target}_output"]
    return {k: v for k, v in variables.items() if k.startswith("step_") and k.endswith("_output")}


def _execution_context() -> Tuple[Optional[str], Optional[str]]:
    """(execution id, workflow name) from the local engine or the Temporal activity."""
    from app.services.workflow_engine.execution_logs import CURRENT_EXECUTION

    execution_id = CURRENT_EXECUTION.get()
    workflow_name = None
    try:
        from app.rules import runtime as rules_runtime

        wf_ctx = rules_runtime.current_workflow()
        workflow_name = getattr(wf_ctx, "subject_id", None) if wf_ctx else None
    except Exception:  # noqa: BLE001
        pass
    try:
        from temporalio import activity

        if activity.in_activity():
            info = activity.info()
            execution_id = execution_id or info.workflow_id
            workflow_name = workflow_name or info.workflow_type
    except Exception:  # noqa: BLE001
        pass
    return execution_id, workflow_name


def open_monitoring_entry(step: WorkflowStep, variables: Dict[str, Any], output: Any) -> None:
    from app.services.workflow_engine import reviews

    execution_id, workflow_name = _execution_context()
    if not execution_id:
        return
    try:
        reviews.open_review(execution_id, f"{step.id}", workflow_name=workflow_name, payload=output,
                            title=f"Monitor: {step.id}", engine="monitor")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not open the monitoring entry for %s: %s", step.id, exc)


def open_review(step: Any, variables: Dict[str, Any]) -> Dict[str, Any]:
    """Activity body for review steps on Temporal: open the review row, return its terms."""
    from app.config import settings
    from app.services.workflow_engine import reviews

    if isinstance(step, dict):
        step = WorkflowStep.model_validate(step)
    cfg = step.config or {}
    sla = int(cfg.get("sla_seconds") or settings.HUMAN_REVIEW_TIMEOUT_SECONDS)
    on_timeout = cfg.get("on_timeout") or "fail"
    if _sampled_out(cfg):
        return {"skip": True, "review_id": None, "sla_seconds": sla, "on_timeout": "approve"}
    execution_id, workflow_name = _execution_context()
    row = reviews.open_review(execution_id or "unknown", step.id, workflow_name=workflow_name,
                              payload=_review_payload(step, variables), title=cfg.get("title"),
                              instructions=cfg.get("instructions"), reviewer_role=cfg.get("reviewer_role"),
                              editable=cfg.get("editable_fields") or cfg.get("editable"), sla_seconds=sla,
                              engine="temporal")
    return {"review_id": row["id"], "sla_seconds": sla, "on_timeout": on_timeout}


async def run_human_review_step(step: WorkflowStep, variables: Dict[str, Any]) -> StepResult:
    from app.config import settings
    from app.services.workflow_engine import reviews
    from app.services.workflow_engine.execution_logs import CURRENT_EXECUTION

    started = time.monotonic()
    cfg = step.config or {}
    execution_id = CURRENT_EXECUTION.get()
    if not execution_id:
        return StepResult(step_id=step.id, status="failed", error="A human review needs a running execution to wait in.")
    if _sampled_out(cfg):
        return StepResult(step_id=step.id, status="completed", output={"review": {"decision": "not_sampled"}},
                          output_preview="Not sampled for review", duration_ms=_ms(started))
    sla = int(cfg.get("sla_seconds") or settings.HUMAN_REVIEW_TIMEOUT_SECONDS)
    _, workflow_name = _execution_context()
    try:
        row = reviews.open_review(execution_id, step.id, workflow_name=workflow_name,
                                  payload=_review_payload(step, variables), title=cfg.get("title"),
                                  instructions=cfg.get("instructions"), reviewer_role=cfg.get("reviewer_role"),
                                  editable=cfg.get("editable_fields") or cfg.get("editable"), sla_seconds=sla,
                                  engine="local")
        logger.info("Step %s waits for a human review (#%s, SLA %ss)", step.id, row["id"], sla)
        decided = await reviews.wait(execution_id, step.id, row["id"], sla)
    except Exception as exc:  # noqa: BLE001
        return StepResult(step_id=step.id, status="failed", error=str(exc), duration_ms=_ms(started))
    status = decided.get("status")
    review_info = {"comment": decided.get("comment"), "decided_by": decided.get("decided_by"), "review_id": row["id"]}
    if status == "timed_out":
        on_timeout = cfg.get("on_timeout") or "fail"
        if on_timeout == "approve":
            return StepResult(step_id=step.id, status="completed",
                              output={"review": {"decision": "approved", **review_info, "comment": "approved on timeout"}},
                              output_preview="Approved automatically after the SLA", duration_ms=_ms(started))
        escalate_to = cfg.get("escalate_to")
        if on_timeout == "escalate":
            reviews.mark_escalated(row["id"])
        msg = f"No review decision within {sla}s" + (f" — escalated to {escalate_to}." if escalate_to else ".")
        return StepResult(step_id=step.id, status="failed", error=msg, duration_ms=_ms(started))
    if status == "rejected":
        return StepResult(step_id=step.id, status="failed",
                          error=f"Rejected by the reviewer: {decided.get('comment') or 'no reason given'}",
                          duration_ms=_ms(started))
    decision = "approved" if status == "approved" else "corrected"
    edits = decided.get("edits") or {}
    output = {"review": {"decision": decision, **review_info}, **(edits if isinstance(edits, dict) else {})}
    return StepResult(step_id=step.id, status="completed", output=output,
                      output_preview=f"Review {decision}", duration_ms=_ms(started))


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


# =========================================================================== guardrails
def guardrail_block(exc: Any) -> List[str]:
    text = str(exc)
    if "blocked by guardrail" not in text.lower():
        return []
    return sorted(set(_VIOLATED.findall(text)))


def blocked_categories(error: Optional[str]) -> List[str]:
    m = _BLOCKED_ON.search(error or "")
    if not m:
        return []
    return re.findall(r"'([a-z_]+)'", m.group(1))


def guardrail_message(agent_id: str, exc: Any) -> str:
    cats = guardrail_block(exc)
    shown = ", ".join(f"'{c}'" for c in cats) or "'unknown'"
    return (f"Blocked by guardrail policy: agent {agent_id}'s own moderation guardrail stopped this step on {shown}. "
            "If this content is expected for the task, set its threshold to 1 under Agents → the agent → Guardrails. "
            f"[{str(exc)[:300]}]")


# =========================================================================== conversations path
def needs_conversations(exc: Any) -> bool:
    text = str(exc).lower()
    if "connector is not supported" in text:
        return True
    return "invalid_tools" in text and ("connector" in text or "not supported" in text)


async def run_with_handoffs(client: Any, agent_id: str, query: str, step_id: str,
                            max_rounds: int = 10) -> Tuple[str, int, bool, List[str]]:
    from app.services import tool_registry

    resp = await asyncio.to_thread(lambda: client.conversations.start(agent_id=agent_id, inputs=query,
                                                                      handoff_execution="server"))
    conversation_id = _get(resp, "conversation_id")
    answer = ""
    agents_seen: List[str] = [agent_id]
    rounds = 0
    for rounds in range(1, max_rounds + 1):
        texts, calls = [], []
        for entry in _get(resp, "outputs") or []:
            etype = _get(entry, "type")
            if etype == "message.output":
                texts.append(_message_text(entry))
            elif etype == "function.call":
                calls.append(entry)
            elif etype == "agent.handoff":
                target = _get(entry, "next_agent_id")
                if target and target not in agents_seen:
                    agents_seen.append(target)
        if texts:
            answer = "\n".join(t for t in texts if t)
        if not calls:
            return answer, rounds, False, agents_seen
        results = []
        for call in calls:
            name = _get(call, "name")
            raw = _get(call, "arguments") or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except ValueError:
                args = {}
            out = await tool_registry.execute_tool(name, args)
            results.append({"type": "function.result", "tool_call_id": _get(call, "tool_call_id") or _get(call, "id"),
                            "result": out if isinstance(out, str) else json.dumps(out, default=str)})
        resp = await asyncio.to_thread(lambda: client.conversations.append(conversation_id=conversation_id,
                                                                           inputs=results))
    logger.warning("Step %s: stopped after %d conversation rounds", step_id, rounds)
    return answer, rounds, True, agents_seen


# =========================================================================== agent steps
def _archetype(cfg: Dict[str, Any]) -> Dict[str, Any]:
    a = cfg.get("archetype")
    if hasattr(a, "model_dump"):
        a = a.model_dump()
    return a if isinstance(a, dict) else {}


def _build_query(step: WorkflowStep, variables: Dict[str, Any]) -> Tuple[str, List[str]]:
    from app.services.workflow_engine import output_contracts, structured_output

    cfg = step.config or {}
    missing: List[str] = []
    template = cfg.get("query_template") or cfg.get("query") or ""
    query = substitute_double_brackets(template, variables, missing, mark_missing=True)
    if missing:
        logger.warning("Step %s: references not available: %s", step.id, ", ".join(sorted(set(missing))))
    query += input_records_block(cfg.get("input_records"), variables, missing)
    schema = cfg.get("output_schema")
    if isinstance(schema, dict) and schema:
        query += "\n\n" + structured_output.schema_instruction(schema)
        fields = list(cfg.get("output_fields") or [])
        cfg["output_fields"] = fields + [f for f in structured_output.top_fields(schema) if f not in fields]
    elif cfg.get("output_fields"):
        query += "\n\n" + output_contracts.contract_instruction(cfg["output_fields"])
    reqs = output_contracts.requirements_instruction(cfg.get("output_requirements"))
    if reqs:
        query += "\n\n" + reqs
    return query, missing


def _preview(value: Any, n: int = 1000) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text[:n] + ("..." if len(text) > n else "")


async def run_agent_step(step: WorkflowStep, variables: Dict[str, Any]) -> StepResult:
    from app.dependencies import get_ai_client
    from app.services import tool_registry
    from app.services.workflow_engine import output_contracts, structured_output

    started = time.monotonic()
    cfg = step.config or {}
    archetype = _archetype(cfg)
    agent_ref = cfg.get("agent_id") or cfg.get("agent_name")
    input_preview = (cfg.get("query_template") or cfg.get("instructions") or "")[:1000]
    agent_token = None
    rules_token = None
    try:
        client = get_ai_client()
        query, _missing = _build_query(step, variables)
        if not agent_ref:
            from app.services import orchestrator_service

            result = await orchestrator_service.orchestrate(client, query, cfg.get("conversation_id"), cleanup_agent=True)
            text = (_get(result, "response") or "") if not isinstance(result, str) else result
            if not str(text).strip():
                text = f"Orchestrator completed step '{step.id}' but returned no text output."
            parsed = output_contracts.extract_json_object(text, cfg.get("output_fields"))
            output = parsed if parsed is not None else text
            return StepResult(step_id=step.id, status="completed", output=output, duration_ms=_ms(started),
                              input_preview=_preview(query), output_preview=_preview(output))

        agent_id = await asyncio.to_thread(_resolve_agent_id, client, agent_ref)
        messages = _build_multimodal_messages(query, variables)
        plain_messages = list(messages)
        messages = await asyncio.to_thread(_with_native_attachments, client, messages, variables, agent_id)
        base_kwargs: Dict[str, Any] = {}
        if cfg.get("conversation_id"):
            base_kwargs["conversation_id"] = cfg["conversation_id"]
        agent_token = tool_registry.CURRENT_AGENT.set(agent_id)

        wf_rules: List[Any] = []
        agent_rules: List[Any] = []
        max_rounds = int(archetype.get("max_tool_rounds") or 10)
        try:
            from app.rules import engine as rules_engine
            from app.rules import runtime as rules_runtime
            from app.rules import store as rules_store

            wf_ctx = rules_runtime.current_workflow()
            wf_rules = list(getattr(wf_ctx, "rules", []) or []) if wf_ctx else []
            agent_rules = await asyncio.to_thread(rules_store.rules_for_agent, agent_id)
            rules_token = rules_runtime.activate(agent_rules, "agent", agent_id)
            max_rounds = rules_engine.tool_round_limit(agent_rules,
                                                       rules_engine.agent_step_tool_limit(wf_rules, max_rounds))
        except ImportError:
            pass

        trace: Dict[str, Any] = {}
        answer = ""
        rounds_used = 0
        hit_tool_limit = False
        agents_seen: List[str] = []
        if archetype.get("handoffs") or agent_id in CONVERSATION_ONLY_AGENTS:
            answer, rounds_used, hit_tool_limit, agents_seen = await run_with_handoffs(client, agent_id, query, step.id,
                                                                                       max_rounds)
        else:
            convo = list(messages)
            for round_ in range(max_rounds):
                rounds_used = round_ + 1
                try:
                    response = await _agent_complete_with_backoff(client, agent_id, convo, step.id, base_kwargs, trace)
                except Exception as exc:  # noqa: BLE001
                    if round_ != 0:
                        raise
                    from app.services import attachments

                    kinds = attachments.refused_kinds(exc)
                    if kinds and variables.get(NATIVE_ATTACHMENTS_KEY):
                        from app.services.workflow_engine import agent_call

                        prof = (await asyncio.to_thread(agent_call.profile, agent_id, client)) or {}
                        attachments.remember_refusal(prof.get("model") or "", kinds)
                        convo = await asyncio.to_thread(_with_native_attachments, client, plain_messages, variables,
                                                        agent_id, kinds)
                        response = await _agent_complete_with_backoff(client, agent_id, convo, step.id, base_kwargs, trace)
                    elif needs_conversations(exc):
                        CONVERSATION_ONLY_AGENTS.add(agent_id)
                        answer, rounds_used, hit_tool_limit, agents_seen = await run_with_handoffs(
                            client, agent_id, query, step.id, max_rounds)
                        break
                    else:
                        raise
                msg = _first_choice_message(response)
                if msg is None:
                    logger.warning("Step %s: no message (finish_reason=%s)", step.id, _finish_reason(response))
                    break
                replay, pending = _pending_tool_round(response)
                calls = pending if replay is not None else _message_tool_calls(msg)
                if not calls:
                    answer = _message_text(msg)
                    break
                parsed_calls = [p for p in (_parse_tool_call(tc, round_) for tc in calls) if p]
                if not parsed_calls:
                    answer = _message_text(msg)
                    break
                if replay is not None:
                    convo = list(plain_messages) + replay
                else:
                    convo.append({"role": "assistant", "content": _message_text(msg) or "",
                                  "tool_calls": [{"id": cid, "type": "function",
                                                  "function": {"name": name, "arguments": raw}}
                                                 for cid, name, raw, _ in parsed_calls]})
                for cid, name, _raw, args in parsed_calls:
                    result = await tool_registry.execute_tool(name, args)
                    convo.append({"role": "tool", "tool_call_id": cid, "name": name,
                                  "content": result if isinstance(result, str) else json.dumps(result, default=str)})
                if round_ == max_rounds - 1:
                    hit_tool_limit = True
                    answer = _message_text(msg) or f"Step '{step.id}' completed after {rounds_used} tool rounds."

        if not str(answer or "").strip():
            answer = f"Step '{step.id}' completed (agent {agent_id} produced no text output)."

        reflection = None
        if "reflective" in (archetype.get("patterns") or []):
            reflection = await reflect(client, step.id, query, answer, archetype.get("criteria"),
                                       archetype.get("reflection_passes") or 1)
            if reflection.get("revised"):
                answer = reflection["answer"]

        rule_outcomes: List[Any] = []
        try:
            from app.rules import engine as rules_engine
            from app.rules import runtime as rules_runtime

            limit_outcomes = rules_engine.tool_limit_outcomes(agent_rules, rounds_used, hit_tool_limit)
            if limit_outcomes:
                rules_runtime.record_current(limit_outcomes)
            answer, outcomes, refusal = rules_engine.check_answer(answer, agent_rules)
            rule_outcomes = list(outcomes or []) + list(limit_outcomes or [])
            if outcomes:
                rules_runtime.record_current(outcomes)
            if refusal:
                raise ValueError(refusal)
            if wf_rules:
                answer = rules_engine.redact_step_result(answer, wf_rules)
        except ImportError:
            pass

        parsed = output_contracts.extract_json_object(answer, cfg.get("output_fields"))
        schema = cfg.get("output_schema")
        if isinstance(schema, dict) and schema:
            parsed, notes = await asyncio.to_thread(structured_output.conform, client, step.id, answer, parsed, schema)
            for note in notes:
                logger.info("Step %s output: %s", step.id, note)
        output = parsed if isinstance(parsed, dict) else answer
        wanted = cfg.get("output_fields") or []
        if wanted:
            if isinstance(output, dict):
                absent = [f for f in wanted if output_contracts.find_field(output, f) is output_contracts.MISSING]
                if absent:
                    logger.warning("Step %s: the answer lacks the fields %s", step.id, ", ".join(absent))
            else:
                logger.warning("Step %s: the answer has no JSON object with the fields %s", step.id, ", ".join(wanted))

        if cfg.get("oversight") == "human_on_the_loop":
            open_monitoring_entry(step, variables, output)

        try:
            from app.observability import tracing

            attrs = {"gen_ai.agent.id": agent_id, "app.agent.prompt": query, "app.agent.answer": answer,
                     "app.agent.tool_rounds": rounds_used, "app.agent.limit": max_rounds,
                     "app.agent.hit_limit": hit_tool_limit, "app.agent.rules": len(rule_outcomes),
                     "app.agent.type": archetype.get("primary_type") or "", "app.agent.handoffs": agents_seen[1:],
                     "app.agent.reflection": (reflection or {}).get("verdict") or ""}
            if trace.get("fallback"):
                attrs["app.agent.answered_by"] = trace.get("model")
                attrs["app.agent.fallback_reason"] = trace.get("why")
            tracing.annotate(attrs)
        except Exception:  # noqa: BLE001
            pass
        return StepResult(step_id=step.id, status="completed", output=output, duration_ms=_ms(started),
                          input_preview=_preview(query), output_preview=_preview(answer))
    except Exception as exc:  # noqa: BLE001 - every runner returns a StepResult
        message = guardrail_message(str(agent_ref), exc) if guardrail_block(exc) else str(exc)
        logger.warning("Step %s failed: %s", step.id, message)
        return StepResult(step_id=step.id, status="failed", error=message, duration_ms=_ms(started),
                          input_preview=input_preview)
    finally:
        if agent_token is not None:
            try:
                from app.services import tool_registry as _tr

                _tr.CURRENT_AGENT.reset(agent_token)
            except ValueError:
                pass
        if rules_token is not None:
            try:
                from app.rules import runtime as rules_runtime

                rules_runtime.reset(rules_token)
            except Exception:  # noqa: BLE001
                pass


async def run_goal_step(step: WorkflowStep, variables: Dict[str, Any]) -> StepResult:
    from app.config import settings
    from app.dependencies import get_ai_client

    cfg = step.config or {}
    archetype = _archetype(cfg)
    budget = max(1, min(6, int(archetype.get("goal_iterations") or settings.GOAL_MAX_ITERATIONS or 3)))
    criteria = archetype.get("criteria") or ["The goal stated in the request is fully achieved"]
    base_template = cfg.get("query_template") or cfg.get("query") or ""
    result: Optional[StepResult] = None
    done, reason, remaining = False, "", ""
    vars_ = dict(variables)
    i = 0
    for i in range(1, budget + 1):
        step_i = step.model_copy(deep=True)
        if i > 1:
            step_i.config["query_template"] = (
                base_template + "\n\nPROGRESS SO FAR (your previous attempt):\n{{__goal_progress}}\n\nWHAT REMAINS:\n"
                "{{__goal_remaining}}\n\nRe-plan from here, continue the work, and return the complete result — not only "
                "the new part.")
        result = await run_agent_step(step_i, vars_)
        if result.status != "completed":
            return result
        answer = result.output if isinstance(result.output, str) else json.dumps(result.output, ensure_ascii=False,
                                                                                    default=str)
        try:
            client = get_ai_client()
            user = (f"REQUEST:\n{substitute_double_brackets(base_template, variables)[:6000]}\n\nCRITERIA:\n"
                    + "\n".join(f"- {c}" for c in criteria) + f"\n\nANSWER:\n{answer[:12000]}")
            verdict = await _decide_json(client, settings.REFLECTION_MODEL, GOAL_EVALUATION_PROMPT, user)
            done = bool(verdict.get("done"))
            reason = str(verdict.get("reason") or "")
            remaining = str(verdict.get("remaining") or "")
        except Exception as exc:  # noqa: BLE001 - a judge failure stops the loop as done
            done, reason, remaining = True, f"goal check unavailable: {exc}", ""
        if done:
            break
        vars_["__goal_progress"] = answer[:8000]
        vars_["__goal_remaining"] = remaining or reason
    assert result is not None
    goal = {"iterations": i, "budget": budget, "done": done, "reason": reason, "remaining": remaining}
    if isinstance(result.output, dict):
        result.output = {**result.output, "_goal": goal}
    state = "met" if done else "not met"
    result.output_preview = f"[goal {state} after {i} of {budget} iteration(s)] " + (result.output_preview or "")
    return result


async def run_agent_or_goal_step(step: WorkflowStep, variables: Dict[str, Any]) -> StepResult:
    if _archetype(step.config or {}).get("primary_type") == "goal":
        return await run_goal_step(step, variables)
    return await run_agent_step(step, variables)


# =========================================================================== tool steps
def _is_missing_tool(text: Any) -> bool:
    t = str(text or "").lower()
    return "not found" in t or "not approved" in t or "no module path" in t


def _is_tool_error(value: Any) -> bool:
    if isinstance(value, dict) and value.get("error"):
        return True
    text = value if isinstance(value, str) else ""
    return text.strip().startswith("Error:") or (bool(text) and _is_missing_tool(text) and text.lower().startswith("tool"))


async def _recover_missing_activity(step: WorkflowStep, tool_name: str) -> Tuple[bool, str]:
    req = (step.config or {}).get("code_requirement")
    if not req:
        return False, (f"Activity '{tool_name}' does not exist on the tool service, and this step carries no "
                       "specification to rebuild it from. Re-plan the workflow, or restore the activity.")
    try:
        from app.layers.codegen import resolve_code_need
        from app.layers.codegen.contracts import CodeNeed

        need = CodeNeed(purpose="activity", origin="runtime", intent=f"Rebuild the missing activity '{tool_name}'",
                        name_hint=tool_name, requirement=req)
        outcome = await resolve_code_need(need)
    except Exception as exc:  # noqa: BLE001
        return False, f"Activity '{tool_name}' is missing and could not be rebuilt: {exc}"
    status = _get(outcome, "status")
    if status in ("reused", "built"):
        step.config.pop("tool_version", None)
        return True, ""
    return False, f"Activity '{tool_name}' is missing and could not be rebuilt ({status}): {_get(outcome, 'message') or ''}"


async def run_tool_step(step: WorkflowStep, variables: Dict[str, Any]) -> StepResult:
    from app.services import bundled_tools, tool_registry
    from app.services.workflow_engine import conform

    started = time.monotonic()
    cfg = step.config or {}
    tool_name = cfg.get("tool_name") or ""
    template = cfg.get("arguments") if cfg.get("arguments") is not None else cfg.get("arguments_template") or {}
    try:
        params = await _tool_parameters(tool_name)
        types = _param_types(params)
        args, unresolved = _resolve_arguments(template, variables, types)
        if unresolved:
            refs = ", ".join("{{" + u + "}}" for u in dict.fromkeys(unresolved))
            hint = _produced_fields_hint(unresolved, variables)
            return StepResult(step_id=step.id, status="failed", duration_ms=_ms(started), input_preview=_preview(template),
                              error=(f"Arguments reference {refs}, which no earlier step produced. Either the producing "
                                     "step has not run yet, or it returns different field names from the ones "
                                     "referenced." + (f" ({hint})" if hint else "")))
        if params:
            args, notes = conform.conform_arguments(args, params)
            for note in notes:
                logger.info("Step %s arguments: %s", step.id, note)
            problems = conform.argument_problems(args, params)
            if problems:
                alt = _unwrapped_arguments(args, types)
                if alt is not None and not conform.argument_problems(alt, params):
                    args = alt
                else:
                    return StepResult(step_id=step.id, status="failed", duration_ms=_ms(started),
                                      input_preview=_preview(args),
                                      error=f"{tool_name}: the arguments do not match the activity's input schema — "
                                            + "; ".join(problems))
        version = cfg.get("tool_version")
        raw = await tool_registry.execute_tool(tool_name, args, version=version)
        if _is_missing_tool(raw) and isinstance(raw, str) and not bundled_tools.enabled():
            ok, message = await _recover_missing_activity(step, tool_name)
            if not ok:
                return StepResult(step_id=step.id, status="failed", error=message, duration_ms=_ms(started),
                                  input_preview=_preview(args))
            await tool_registry.refresh_dynamic_tools()
            raw = await tool_registry.execute_tool(tool_name, args)
        parsed = _as_data(raw)
        err = _envelope_error(parsed)
        if err or _is_tool_error(parsed):
            alt = _unwrapped_arguments(args, types)
            if alt is not None:
                retry = _as_data(await tool_registry.execute_tool(tool_name, alt, version=cfg.get("tool_version")))
                if not _envelope_error(retry) and not _is_tool_error(retry):
                    args, parsed, err = alt, retry, None
        if err or _is_tool_error(parsed):
            detail = conform.argument_problem(args, params) if params else ""
            text = err or (parsed.get("error") if isinstance(parsed, dict) else str(parsed)[:1000])
            return StepResult(step_id=step.id, status="failed", duration_ms=_ms(started), input_preview=_preview(args),
                              error=f"{tool_name}: {text}" + (f" — {detail}" if detail else ""))
        output = _unwrap(parsed)
        return StepResult(step_id=step.id, status="completed", output=output, duration_ms=_ms(started),
                          input_preview=_preview(args), output_preview=_preview(output))
    except Exception as exc:  # noqa: BLE001
        return StepResult(step_id=step.id, status="failed", error=f"{tool_name}: {exc}", duration_ms=_ms(started))


# =========================================================================== condition / transform
def substitute_for_eval(expression: str, variables: Dict[str, Any]) -> str:
    def repl(m: "re.Match") -> str:
        value = lookup_filtered(m.group(1).strip(), variables)
        if value is _MISSING or value is None:
            return "None"
        if isinstance(value, bool):
            return "True" if value else "False"
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return "True" if value.strip().lower() == "true" else "False"
        if isinstance(value, (int, float)):
            return repr(value)
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str)
        return repr(value)

    return _EVAL_REF.sub(repl, expression)


async def run_condition_step(step: WorkflowStep, variables: Dict[str, Any]) -> StepResult:
    from app.services.workflow_engine import expression_sandbox

    started = time.monotonic()
    cfg = step.config or {}
    expression = cfg.get("expression") or "True"
    try:
        text = substitute_for_eval(expression, variables)
        result = bool(expression_sandbox.eval_condition(text))
        nxt = cfg.get("true_step") if result else cfg.get("false_step")
        nxt = nxt or cfg.get("fallback_step")
        return StepResult(step_id=step.id, status="completed", output={"condition_result": result, "next_step": nxt},
                          duration_ms=_ms(started), input_preview=text[:1000], output_preview=f"{result} → {nxt}")
    except Exception as exc:  # noqa: BLE001
        if cfg.get("fallback_step"):
            logger.warning("Step %s: condition failed (%s); taking the fallback step", step.id, exc)
            return StepResult(step_id=step.id, status="completed",
                              output={"condition_result": False, "next_step": cfg["fallback_step"]},
                              duration_ms=_ms(started), output_preview=f"fallback → {cfg['fallback_step']}")
        return StepResult(step_id=step.id, status="failed", error=f"Condition failed: {exc}", duration_ms=_ms(started))


async def run_transform_step(step: WorkflowStep, variables: Dict[str, Any]) -> StepResult:
    from app.services.workflow_engine import expression_sandbox

    started = time.monotonic()
    cfg = step.config or {}
    try:
        output: Dict[str, Any] = {}
        for key, spec in (cfg.get("mappings") or {}).items():
            if isinstance(spec, str) and spec.startswith("$"):
                output[key] = variables.get(spec[1:])
            elif isinstance(spec, str) and "{{" in spec:
                output[key] = substitute_double_brackets(spec, variables)
            else:
                output[key] = spec
        code = cfg.get("transform_code")
        if code:
            result = await asyncio.to_thread(expression_sandbox.run_transform, code, variables, output)
            if result is not None:
                output = result
        return StepResult(step_id=step.id, status="completed", output=output, duration_ms=_ms(started),
                          output_preview=_preview(output))
    except Exception as exc:  # noqa: BLE001
        return StepResult(step_id=step.id, status="failed", error=f"Transform failed: {exc}", duration_ms=_ms(started))


# =========================================================================== connector steps
def _check_connector_rules(step: WorkflowStep, connector_id: str) -> None:
    try:
        from app.rules import engine as rules_engine
        from app.rules import runtime as rules_runtime
    except ImportError:
        return
    wf_ctx = rules_runtime.current_workflow()
    rules = list(getattr(wf_ctx, "rules", []) or []) if wf_ctx else []
    if not rules:
        return
    outcomes, refusal = rules_engine.check_connector_step(step, connector_id, rules)
    if outcomes:
        rules_runtime.record(outcomes, "workflow", getattr(wf_ctx, "subject_id", None), None, wf_ctx)
    if refusal:
        raise PermissionError(refusal)


def resolve_connector_arguments(step: Any, variables: Dict[str, Any]) -> Dict[str, Any]:
    cfg = (step.get("config") if isinstance(step, dict) else step.config) or {}
    template = cfg.get("arguments") if cfg.get("arguments") is not None else cfg.get("arguments_template") or {}

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return substitute_double_brackets(value, variables)
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        return value

    out = walk(template)
    return out if isinstance(out, dict) else {"input": out}


async def run_connector_step(step: WorkflowStep, variables: Dict[str, Any]) -> StepResult:
    from app.services import connector_service

    started = time.monotonic()
    cfg = step.config or {}
    connector = cfg.get("connector_id") or cfg.get("connector_name")
    tool = cfg.get("tool_name")
    if not connector:
        return StepResult(step_id=step.id, status="failed", error="Connector step is missing 'connector_id'")
    if not tool:
        return StepResult(step_id=step.id, status="failed", error="Connector step is missing 'tool_name'")
    try:
        _check_connector_rules(step, connector)
        args = resolve_connector_arguments(step, variables)
        result = await connector_service.call_connector_tool(connector, tool, args,
                                                             credentials_name=cfg.get("credentials_name"))
        if isinstance(result, dict) and result.get("isError"):
            raise RuntimeError(connector_service.flatten_tool_result(result))
        output = connector_service.flatten_tool_result(result)
        return StepResult(step_id=step.id, status="completed", output=output, duration_ms=_ms(started),
                          input_preview=_preview(args), output_preview=_preview(output))
    except Exception as exc:  # noqa: BLE001
        return StepResult(step_id=step.id, status="failed", error=str(exc), duration_ms=_ms(started))


STEP_RUNNERS = {
    StepType.AGENT: run_agent_or_goal_step,
    StepType.TOOL: run_tool_step,
    StepType.CONNECTOR: run_connector_step,
    StepType.CONDITION: run_condition_step,
    StepType.TRANSFORM: run_transform_step,
    StepType.HUMAN_REVIEW: run_human_review_step,
}


# =========================================================================== entry point
async def run_step(step: Any, variables: Dict[str, Any]) -> StepResult:
    from app.observability import tracing
    from app.services.workflow_engine import dry_run
    from app.services.workflow_engine.execution_logs import CURRENT_EXECUTION, CURRENT_STEP

    if isinstance(step, dict):
        step = WorkflowStep.model_validate(step)
    stype = step.type.value if isinstance(step.type, StepType) else str(step.type)
    cfg = step.config or {}
    attrs: Dict[str, Any] = {
        "app.step.id": step.id, "app.step.type": stype, "app.step.description": step.description or "",
        "app.step.config": cfg, "app.step.parallel_group": step.parallel_group or "",
        "app.step.variables": sorted(variables.keys()),
    }
    if stype == "agent":
        attrs["gen_ai.agent.id"] = cfg.get("agent_id") or cfg.get("agent_name") or ""
    elif stype == "tool":
        attrs["gen_ai.tool.name"] = cfg.get("tool_name") or ""

    parent = None
    in_worker = False
    info = tracing.temporal_activity_info()
    if info and not tracing.current_span().get_span_context().is_valid:
        in_worker = True
        parent = tracing.workflow_remote_parent(info["execution_id"])
        attrs.update({tracing.GEN_AI_WORKFLOW_NAME: info.get("workflow_type") or "",
                      "app.execution.id": info["execution_id"], "app.execution.source": "temporal",
                      "app.activity.type": info.get("activity_type") or "", "app.activity.attempt": info.get("attempt")})
    else:
        try:
            from app.rules import runtime as rules_runtime

            wf_ctx = rules_runtime.current_workflow()
            if wf_ctx and getattr(wf_ctx, "subject_id", None):
                attrs[tracing.GEN_AI_WORKFLOW_NAME] = wf_ctx.subject_id
        except Exception:  # noqa: BLE001
            pass
        if CURRENT_EXECUTION.get():
            attrs["app.execution.id"] = CURRENT_EXECUTION.get()

    step_token = CURRENT_STEP.set(step.id)
    started = time.monotonic()
    try:
        with tracing.span(f"step {step.id}", "step", attrs=attrs, parent=parent) as span:
            if dry_run.stubs(step):
                result = dry_run.stub_result(step, variables)
            else:
                runner = STEP_RUNNERS.get(step.type if isinstance(step.type, StepType) else StepType(stype)) \
                    if stype in {t.value for t in StepType} else None
                if runner is None:
                    result = StepResult(step_id=step.id, status="failed", error=f"Unknown step type: {stype}")
                else:
                    try:
                        from app.workflow_inputs import documents

                        run_vars = documents.materialise(variables)
                        if stype == "agent":
                            native = documents.native_attachments(step, variables)
                            if native:
                                run_vars = {**run_vars, NATIVE_ATTACHMENTS_KEY: native}
                    except ImportError:
                        run_vars = variables
                    result = await runner(step, run_vars)
            if result.duration_ms is None:
                result.duration_ms = _ms(started)
            out_attrs = {"app.step.status": result.status, "app.step.duration_ms": result.duration_ms,
                         "app.step.input": result.input_preview or "", "app.step.output": result.output_preview or "",
                         "app.step.error": result.error or ""}
            if isinstance(result.output, dict) and result.output.get("next_step"):
                out_attrs["app.step.next"] = result.output["next_step"]
            tracing.set_attrs(span, out_attrs)
            if result.status == "failed":
                tracing.mark_error(span, result.error or "step failed", error_type="step_failed")
    finally:
        CURRENT_STEP.reset(step_token)
        if in_worker:
            try:
                await asyncio.to_thread(tracing.flush)
            except Exception:  # noqa: BLE001
                pass
    return result
