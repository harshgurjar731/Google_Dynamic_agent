"""Pure conversions between role/content chat payloads and Gemini types.

``to_gemini`` / ``tools_to_gemini`` / ``schema_for_gemini`` /
``response_format_to_config`` / ``tool_choice_to_config`` build requests;
``from_gemini`` / ``chunk_from_gemini`` map responses back to ``ports`` values.
No network calls except the bounded https image download in ``_image_part``
(kept here so every adapter converts images the same way).

Gemini rules this module enforces:
- system messages (wherever they are) are joined in order into the system
  instruction; ``assistant`` -> ``model``; tool results become function-response
  parts in one ``user`` content per turn;
- a ``model`` content with function calls must be followed by exactly the
  matching function responses (same id, name and count); a missing result gets a
  synthetic ``{"content": "No result was recorded."}``;
- Gemini 3.x/4 require the ``thought_signature`` of each function call to be sent
  back with that call. Signatures are remembered per tool-call id; for history the
  app did not produce in this process the documented validator-skip value is sent.
"""
from __future__ import annotations

import base64
import copy
import json
import logging
import re
import threading
import uuid
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.providers.ports import ChatChunk, ChatResult, ToolCall, ToolCallDelta, Usage

logger = logging.getLogger(__name__)

MAX_INLINE_BYTES = 20 * 1024 * 1024
NO_RESULT = {"content": "No result was recorded."}
SKIP_SIGNATURE = b"skip_thought_signature_validator"

FINISH_SAFETY = {"SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "RECITATION", "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "MODEL_ARMOR"}

# --------------------------------------------------------------------------- thought signatures
_sig_lock = threading.Lock()
_signatures: "OrderedDict[str, bytes]" = OrderedDict()
_SIG_MAX = 20000


def remember_signature(call_id: str, signature: Optional[bytes]) -> None:
    if not call_id or not signature:
        return
    with _sig_lock:
        _signatures[call_id] = signature
        _signatures.move_to_end(call_id)
        while len(_signatures) > _SIG_MAX:
            _signatures.popitem(last=False)


def signature_for(call_id: Optional[str]) -> bytes:
    if call_id:
        with _sig_lock:
            sig = _signatures.get(call_id)
        if sig:
            return sig
    return SKIP_SIGNATURE


def new_call_id() -> str:
    return "call_" + uuid.uuid4().hex[:12]


# --------------------------------------------------------------------------- helpers
def _types():
    from google.genai import types

    return types


def _parse_json_maybe(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str):
        s = value.strip()
        if s[:1] in "{[":
            try:
                return json.loads(s)
            except ValueError:
                return value
    return value


def _response_payload(content: Any) -> Dict[str, Any]:
    if isinstance(content, list):  # chunk list -> text
        content = "".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return {"content": _parse_json_maybe(content if content is not None else "")}


def _text_of(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for c in content:
            if isinstance(c, dict) and c.get("type") == "text":
                out.append(c.get("text", ""))
            elif isinstance(c, str):
                out.append(c)
        return "".join(out)
    return str(content)


_DATA_URL = re.compile(r"^data:([^;,]+)?(;base64)?,(.*)$", re.S)


def _data_url_part(url: str):
    types = _types()
    m = _DATA_URL.match(url)
    if not m:
        return None
    mime = m.group(1) or "application/octet-stream"
    payload = m.group(3)
    data = base64.b64decode(payload) if m.group(2) else payload.encode("utf-8")
    return types.Part.from_bytes(data=data, mime_type=mime)


def _guess_mime(url: str, default: str) -> str:
    lower = url.lower().split("?", 1)[0]
    for ext, mime in ((".png", "image/png"), (".jpg", "image/jpeg"), (".jpeg", "image/jpeg"), (".gif", "image/gif"),
                      (".webp", "image/webp"), (".pdf", "application/pdf"), (".mp3", "audio/mpeg"), (".wav", "audio/wav")):
        if lower.endswith(ext):
            return mime
    return default


def _download(url: str) -> Tuple[bytes, str]:
    import httpx

    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        with client.stream("GET", url) as r:
            r.raise_for_status()
            mime = (r.headers.get("content-type") or "").split(";")[0].strip()
            buf = bytearray()
            for chunk in r.iter_bytes():
                buf.extend(chunk)
                if len(buf) > MAX_INLINE_BYTES:
                    raise ValueError("The file is larger than 20 MB.")
    return bytes(buf), mime


def _url_part(url: str, default_mime: str):
    types = _types()
    if url.startswith("data:"):
        return _data_url_part(url)
    if url.startswith("gs://"):
        return types.Part.from_uri(file_uri=url, mime_type=_guess_mime(url, default_mime))
    if url.startswith(("http://", "https://")):
        data, mime = _download(url)
        return types.Part.from_bytes(data=data, mime_type=mime or _guess_mime(url, default_mime))
    return None


def _chunk_parts(chunk: Any) -> List[Any]:
    """One content chunk -> Gemini parts (thinking chunks are dropped)."""
    types = _types()
    if isinstance(chunk, str):
        return [types.Part.from_text(text=chunk)] if chunk else []
    if not isinstance(chunk, dict):
        return [types.Part.from_text(text=str(chunk))]
    ctype = chunk.get("type")
    if ctype == "text":
        text = chunk.get("text", "")
        return [types.Part.from_text(text=text)] if text else []
    if ctype == "thinking":
        return []
    try:
        if ctype == "image_url":
            ref = chunk.get("image_url")
            url = ref.get("url") if isinstance(ref, dict) else ref
            part = _url_part(str(url or ""), "image/png")
            if part is not None:
                return [part]
        elif ctype == "document_url":
            url = chunk.get("document_url")
            url = url.get("url") if isinstance(url, dict) else url
            part = _url_part(str(url or ""), "application/pdf")
            if part is not None:
                return [part]
        elif ctype == "input_audio":
            audio = chunk.get("input_audio") or {}
            data = audio.get("data", "")
            fmt = (audio.get("format") or "wav").lower()
            return [types.Part.from_bytes(data=base64.b64decode(data), mime_type=f"audio/{fmt}")]
    except Exception as exc:
        logger.info("chunk %s could not be attached: %s", ctype, exc)
        return [types.Part.from_text(text=f"[{ctype} could not be attached: {exc}]")]
    return [types.Part.from_text(text=f"[unsupported content of type {ctype!r}]")]


def _content_parts(content: Any) -> List[Any]:
    if content is None:
        return []
    if isinstance(content, str):
        return _chunk_parts(content)
    if isinstance(content, list):
        parts: List[Any] = []
        for c in content:
            parts.extend(_chunk_parts(c))
        return parts
    return _chunk_parts(str(content))


def _get(msg: Any, key: str, default: Any = None) -> Any:
    if isinstance(msg, dict):
        return msg.get(key, default)
    return getattr(msg, key, default)


def _tool_call_fields(tc: Any) -> Tuple[str, str, Any]:
    fn = _get(tc, "function")
    if fn is not None:
        name = _get(fn, "name")
        args = _get(fn, "arguments")
    else:
        name = _get(tc, "name")
        args = _get(tc, "arguments")
    cid = _get(tc, "id") or new_call_id()
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except ValueError:
            args = {"input": args}
    return cid, name or "", args or {}


# --------------------------------------------------------------------------- requests
def to_gemini(messages: Iterable[Any]) -> Tuple[Optional[str], List[Any]]:
    """Chat messages -> (system_instruction | None, contents)."""
    types = _types()
    system: List[str] = []
    contents: List[Any] = []
    pending: List[Tuple[str, str]] = []  # (id, name) of calls awaiting responses
    responses: Dict[str, Any] = {}
    response_order: List[str] = []

    def flush_responses() -> None:
        nonlocal pending, responses, response_order
        if not pending and not responses:
            return
        parts = []
        by_name: Dict[str, List[str]] = {}
        for rid in response_order:
            by_name.setdefault(responses[rid][0], []).append(rid)
        used = set()
        for cid, name in pending:
            rid = cid if cid in responses else None
            if rid is None:  # pair by name and order when ids differ
                for cand in by_name.get(name, []):
                    if cand not in used:
                        rid = cand
                        break
            if rid is not None:
                used.add(rid)
                payload = responses[rid][1]
            else:
                payload = dict(NO_RESULT)
            parts.append(types.Part(function_response=types.FunctionResponse(id=cid, name=name, response=payload)))
        if parts:
            contents.append(types.Content(role="user", parts=parts))
        pending, responses, response_order = [], {}, []

    for msg in messages:
        role = _get(msg, "role")
        content = _get(msg, "content")
        if role == "system":
            text = _text_of(content)
            if text:
                system.append(text)
            continue
        if role == "tool":
            tid = _get(msg, "tool_call_id") or new_call_id()
            name = _get(msg, "name") or next((n for c, n in pending if c == tid), "") or "tool"
            responses[tid] = (name, _response_payload(content))
            response_order.append(tid)
            continue
        flush_responses()
        if role == "assistant":
            parts = _content_parts(content)
            calls = _get(msg, "tool_calls") or []
            for tc in calls:
                cid, name, args = _tool_call_fields(tc)
                parts.append(
                    types.Part(
                        function_call=types.FunctionCall(id=cid, name=name, args=args),
                        thought_signature=signature_for(cid),
                    )
                )
                pending.append((cid, name))
            if parts:
                contents.append(types.Content(role="model", parts=parts))
            continue
        parts = _content_parts(content)
        if parts:
            contents.append(types.Content(role="user", parts=parts))
    flush_responses()
    return ("\n\n".join(system) if system else None), contents


def tools_to_gemini(tools: Optional[Iterable[Any]]) -> List[Any]:
    """Function tools -> one Tool with FunctionDeclarations (built-ins handled elsewhere)."""
    types = _types()
    decls = []
    for t in tools or []:
        if _get(t, "type", "function") != "function":
            continue
        fn = _get(t, "function") or t
        name = _get(fn, "name")
        if not name:
            continue
        params = _get(fn, "parameters") or {"type": "object", "properties": {}}
        decl = types.FunctionDeclaration(name=name, description=_get(fn, "description") or "")
        sanitized = schema_for_gemini(params)
        if sanitized.get("properties"):
            decl.parameters = types.Schema.model_validate(sanitized)
        decls.append(decl)
    return [types.Tool(function_declarations=decls)] if decls else []


_DROP_KEYS = {"additionalProperties", "strict", "$schema", "examples", "default", "$id", "$comment", "title"}


def _resolve_ref(ref: str, root: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not ref.startswith("#/"):
        return None
    node: Any = root
    for part in ref[2:].split("/"):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, dict) else None


def schema_for_gemini(schema: Any, _root: Optional[Dict[str, Any]] = None, _depth: int = 0) -> Any:
    """Sanitise a JSON Schema for Gemini: inline local refs, nullable unions, drop rejected keys."""
    if not isinstance(schema, dict):
        return schema
    root = _root if _root is not None else schema
    if _depth > 8:
        return {"type": "object"}
    s = copy.deepcopy(schema)
    if "$ref" in s:
        target = _resolve_ref(str(s.pop("$ref")), root)
        merged = dict(target or {"type": "object"})
        merged.update(s)
        return schema_for_gemini(merged, root, _depth + 1)
    s.pop("$defs", None)
    s.pop("definitions", None)
    for key in list(s):
        if key in _DROP_KEYS:
            s.pop(key)
    if "const" in s:
        s["enum"] = [s.pop("const")]
    for union in ("anyOf", "oneOf"):
        if union in s and isinstance(s[union], list):
            options = [o for o in s[union] if not (isinstance(o, dict) and o.get("type") == "null")]
            had_null = len(options) != len(s[union])
            if len(options) == 1:
                base = schema_for_gemini(options[0], root, _depth + 1)
                s.pop(union)
                rest = {k: v for k, v in s.items()}
                rest.update(base)
                if had_null:
                    rest["nullable"] = True
                return {k: v for k, v in rest.items() if k in _SCHEMA_KEYS}
            s[union] = [schema_for_gemini(o, root, _depth + 1) for o in options]
            if had_null:
                s["nullable"] = True
            if union == "oneOf":
                s["anyOf"] = s.pop("oneOf")
    t = s.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        if len(non_null) != len(t):
            s["nullable"] = True
        s["type"] = non_null[0] if len(non_null) == 1 else (non_null or ["string"])[0]
    if isinstance(s.get("properties"), dict):
        props = {k: schema_for_gemini(v, root, _depth + 1) for k, v in s["properties"].items()}
        s["properties"] = props
        s.setdefault("propertyOrdering", list(props))
        if "required" in s:
            s["required"] = [r for r in s["required"] if r in props]
    if isinstance(s.get("items"), dict):
        s["items"] = schema_for_gemini(s["items"], root, _depth + 1)
    if s.get("type") == "object" and "properties" not in s and "anyOf" not in s:
        s["properties"] = {}
    if "enum" in s and isinstance(s["enum"], list):
        s["enum"] = [str(v) for v in s["enum"] if v is not None]
        s.setdefault("type", "string")
    fmt = s.get("format")
    if fmt and s.get("type") == "string" and fmt not in _STRING_FORMATS:
        s.pop("format")
    return {k: v for k, v in s.items() if k in _SCHEMA_KEYS}


# Keys Gemini's (OpenAPI-style) Schema accepts; anything else is rejected by the API.
_SCHEMA_KEYS = {
    "type", "format", "description", "nullable", "enum", "items", "properties", "required",
    "anyOf", "minimum", "maximum", "minItems", "maxItems", "minLength", "maxLength",
    "minProperties", "maxProperties", "pattern", "propertyOrdering", "example",
}
_STRING_FORMATS = {"date-time", "enum", "date", "time"}


def to_schema(schema: Any) -> Any:
    """Sanitised dict -> ``types.Schema`` (validated client-side, before any call)."""
    types = _types()
    return types.Schema.model_validate(schema_for_gemini(schema))


def response_format_to_config(rf: Any) -> Dict[str, Any]:
    if not rf:
        return {}
    rtype = _get(rf, "type")
    if rtype == "json_object":
        return {"response_mime_type": "application/json"}
    if rtype == "json_schema":
        js = _get(rf, "json_schema") or {}
        schema = _get(js, "schema") or _get(js, "schema_definition") or {}
        if schema:
            return {"response_mime_type": "application/json", "response_schema": to_schema(schema)}
        return {"response_mime_type": "application/json"}
    return {}


def tool_choice_to_config(tc: Any) -> Optional[Any]:
    types = _types()
    if tc is None:
        return None
    mode = None
    allowed = None
    if isinstance(tc, str):
        mode = {"auto": "AUTO", "none": "NONE", "any": "ANY", "required": "ANY"}.get(tc)
    elif isinstance(tc, dict) or hasattr(tc, "function"):
        fn = _get(tc, "function") or {}
        name = _get(fn, "name")
        if name:
            mode, allowed = "ANY", [name]
    if not mode:
        return None
    return types.ToolConfig(
        function_calling_config=types.FunctionCallingConfig(mode=mode, allowed_function_names=allowed)
    )


# --------------------------------------------------------------------------- responses
def _enum_name(v: Any) -> str:
    return str(getattr(v, "name", v) or "")


def map_finish_reason(reason: Any, has_calls: bool) -> str:
    name = _enum_name(reason).upper()
    if name in ("", "STOP", "FINISH_REASON_UNSPECIFIED"):
        return "tool_calls" if has_calls else "stop"
    if name == "MAX_TOKENS":
        return "length"
    if name in FINISH_SAFETY:
        return "error"
    if name == "MALFORMED_FUNCTION_CALL":
        return "malformed_function_call"
    return "tool_calls" if has_calls else "stop"


def usage_from(meta: Any) -> Usage:
    if meta is None:
        return Usage()
    prompt = int(getattr(meta, "prompt_token_count", 0) or 0)
    completion = int(getattr(meta, "candidates_token_count", 0) or 0) + int(getattr(meta, "thoughts_token_count", 0) or 0)
    total = int(getattr(meta, "total_token_count", 0) or 0) or prompt + completion
    return Usage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)


def _parts_of(response: Any) -> Tuple[List[Any], Any]:
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return [], None
    cand = candidates[0]
    content = getattr(cand, "content", None)
    return list(getattr(content, "parts", None) or []), getattr(cand, "finish_reason", None)


def _function_call_of(part: Any) -> Optional[ToolCall]:
    fc = getattr(part, "function_call", None)
    if fc is None:
        return None
    cid = getattr(fc, "id", None) or new_call_id()
    remember_signature(cid, getattr(part, "thought_signature", None))
    args = getattr(fc, "args", None) or {}
    return ToolCall(id=cid, name=getattr(fc, "name", "") or "", arguments=json.dumps(args, ensure_ascii=False))


def _extra_text(part: Any) -> str:
    """Code-execution parts rendered as markdown (code_interpreter built-in)."""
    code = getattr(part, "executable_code", None)
    if code is not None and getattr(code, "code", None):
        return f"\n```python\n{code.code}\n```\n"
    res = getattr(part, "code_execution_result", None)
    if res is not None and getattr(res, "output", None):
        return f"\n```\n{res.output}\n```\n"
    return ""


def block_reason(response: Any) -> Optional[str]:
    fb = getattr(response, "prompt_feedback", None)
    reason = getattr(fb, "block_reason", None) if fb is not None else None
    name = _enum_name(reason)
    return name if name and name != "BLOCKED_REASON_UNSPECIFIED" else None


def from_gemini(response: Any, model: str, want_thinking: bool = False) -> ChatResult:
    parts, finish = _parts_of(response)
    text: List[str] = []
    thoughts: List[str] = []
    calls: List[ToolCall] = []
    for part in parts:
        call = _function_call_of(part)
        if call is not None:
            calls.append(call)
            continue
        ptext = getattr(part, "text", None)
        if ptext:
            (thoughts if getattr(part, "thought", False) else text).append(ptext)
            continue
        extra = _extra_text(part)
        if extra:
            text.append(extra)
    blocked = block_reason(response)
    finish_reason = "error" if blocked else map_finish_reason(finish, bool(calls))
    answer = "".join(text)
    thinking = "".join(thoughts)
    content: Any = answer
    if want_thinking and thinking:
        content = [
            {"type": "thinking", "thinking": [{"type": "text", "text": thinking}]},
            {"type": "text", "text": answer},
        ]
    rid = getattr(response, "response_id", None) or ("gen-" + uuid.uuid4().hex[:16])
    return ChatResult(
        id=rid,
        model=getattr(response, "model_version", None) or model,
        content=content,
        thinking=thinking,
        tool_calls=calls,
        finish_reason=finish_reason,
        usage=usage_from(getattr(response, "usage_metadata", None)),
    )


def safety_reason(response: Any) -> Optional[str]:
    blocked = block_reason(response)
    if blocked:
        return blocked
    _, finish = _parts_of(response)
    name = _enum_name(finish).upper()
    return name if name in FINISH_SAFETY else None


def chunk_from_gemini(chunk: Any, call_index_start: int = 0) -> ChatChunk:
    parts, finish = _parts_of(chunk)
    text: List[str] = []
    thoughts: List[str] = []
    deltas: List[ToolCallDelta] = []
    idx = call_index_start
    for part in parts:
        call = _function_call_of(part)
        if call is not None:
            deltas.append(ToolCallDelta(index=idx, id=call.id, name=call.name, arguments=call.arguments))
            idx += 1
            continue
        ptext = getattr(part, "text", None)
        if ptext:
            (thoughts if getattr(part, "thought", False) else text).append(ptext)
            continue
        extra = _extra_text(part)
        if extra:
            text.append(extra)
    finish_reason = None
    if finish is not None and _enum_name(finish) not in ("", "FINISH_REASON_UNSPECIFIED"):
        finish_reason = map_finish_reason(finish, idx > 0)
    if block_reason(chunk):
        finish_reason = "error"
    meta = getattr(chunk, "usage_metadata", None)
    return ChatChunk(
        content_delta="".join(text),
        thinking_delta="".join(thoughts),
        tool_call_deltas=deltas,
        finish_reason=finish_reason,
        usage=usage_from(meta) if (finish_reason and meta is not None) else None,
    )
