"""The declared workflow input schema.

Type vocabulary, file-input accept groups and limits, ``{{name}}`` reference
parsing, implicit-input discovery and the ``$document`` reference format used in
run payloads (the wire format the frontend sends back on run; keep the key exact).
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Optional

INPUT_TYPES = ("string", "number", "integer", "boolean", "object", "array", "file")

TYPE_ALIASES = {
    "text": "string",
    "str": "string",
    "textarea": "string",
    "int": "integer",
    "float": "number",
    "double": "number",
    "decimal": "number",
    "bool": "boolean",
    "dict": "object",
    "json": "object",
    "map": "object",
    "list": "array",
    "document": "file",
    "upload": "file",
    "attachment": "file",
}

ACCEPT_GROUPS: Dict[str, Dict[str, List[str]]] = {
    "pdf": {"extensions": [".pdf"], "mime": ["application/pdf"]},
    "docx": {
        "extensions": [".docx", ".doc"],
        "mime": [
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/msword",
        ],
    },
    "pptx": {
        "extensions": [".pptx", ".ppt"],
        "mime": [
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "application/vnd.ms-powerpoint",
        ],
    },
    "xlsx": {
        "extensions": [".xlsx", ".xls"],
        "mime": [
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.ms-excel",
        ],
    },
    "csv": {"extensions": [".csv", ".tsv"], "mime": ["text/csv", "text/tab-separated-values"]},
    "text": {
        "extensions": [".txt", ".md", ".markdown", ".json", ".xml", ".html", ".htm", ".rtf"],
        "mime": ["text/plain", "text/markdown", "application/json", "application/xml", "text/xml", "text/html", "application/rtf"],
    },
    "image": {
        "extensions": [".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"],
        "mime": ["image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "image/tiff"],
    },
    "audio": {
        "extensions": [".mp3", ".wav", ".m4a", ".ogg", ".flac", ".webm", ".aac"],
        "mime": ["audio/mpeg", "audio/wav", "audio/x-wav", "audio/mp4", "audio/ogg", "audio/flac", "audio/webm", "audio/aac"],
    },
}
NATIVE_GROUPS = ("image", "audio")
DEFAULT_ACCEPT = ["pdf", "docx", "text"]
DEFAULT_MAX_SIZE_MB = 20
MAX_SIZE_CEILING_MB = 50
MAX_FILES_CEILING = 10
DEFAULT_MULTIPLE_FILES = 5

_REF_RE = re.compile(r"\{{2,}\s*([^{}\s]+?)\s*\}{2,}")
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_STEP_OUTPUT_RE = re.compile(r"^step_.+_output$")


# --------------------------------------------------------------------------- types
def normalise_type(t: Any) -> str:
    if not isinstance(t, str):
        return "string"
    t = t.strip().lower()
    t = TYPE_ALIASES.get(t, t)
    return t if t in INPUT_TYPES else "string"


def valid_name(name: Any) -> bool:
    return isinstance(name, str) and bool(_NAME_RE.match(name))


# --------------------------------------------------------------------------- fields
def _def_get(definition: Any, key: str, default: Any = None) -> Any:
    if isinstance(definition, dict):
        return definition.get(key, default)
    return getattr(definition, key, default)


def declared_fields(definition: Any) -> List[Dict[str, Any]]:
    fields = _def_get(definition, "input_schema") or []
    return [f for f in fields if isinstance(f, dict) and f.get("name")]


def is_file_field(field: Dict[str, Any]) -> bool:
    return normalise_type(field.get("type")) == "file"


def file_fields(definition: Any) -> List[Dict[str, Any]]:
    return [f for f in declared_fields(definition) if is_file_field(f)]


def field_by_name(definition: Any, name: str) -> Optional[Dict[str, Any]]:
    for f in declared_fields(definition):
        if f.get("name") == name:
            return f
    return None


def accept_of(field: Dict[str, Any]) -> List[str]:
    raw = field.get("accept")
    if isinstance(raw, str):
        raw = [p.strip() for p in raw.split(",")]
    groups = [str(g).strip().lower().lstrip(".") for g in (raw or []) if str(g).strip()]
    known = [g for g in groups if g in ACCEPT_GROUPS]
    return known or list(DEFAULT_ACCEPT)


def unknown_accept(field: Dict[str, Any]) -> List[str]:
    raw = field.get("accept")
    if isinstance(raw, str):
        raw = [p.strip() for p in raw.split(",")]
    return [str(g) for g in (raw or []) if str(g).strip() and str(g).strip().lower().lstrip(".") not in ACCEPT_GROUPS]


def max_size_mb(field: Dict[str, Any]) -> float:
    try:
        v = float(field.get("max_size_mb") or DEFAULT_MAX_SIZE_MB)
    except (TypeError, ValueError):
        v = DEFAULT_MAX_SIZE_MB
    return max(0.1, min(v, MAX_SIZE_CEILING_MB))


def max_files(field: Dict[str, Any]) -> int:
    multiple = field.get("multiple")
    if not multiple:
        return 1
    if multiple is True:
        return DEFAULT_MULTIPLE_FILES
    try:
        n = int(multiple)
    except (TypeError, ValueError):
        return DEFAULT_MULTIPLE_FILES
    return max(1, min(n, MAX_FILES_CEILING))


def normalise_file_field(field: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: v for k, v in field.items() if k not in ("format", "enum", "items", "min", "max", "minimum", "maximum")}
    out["type"] = "file"
    out["accept"] = accept_of(field)
    out["max_size_mb"] = max_size_mb(field)
    n = max_files(field)
    out["multiple"] = n if n > 1 else False
    return out


def accepts_file(field: Dict[str, Any], filename: str, content_type: Optional[str] = None) -> bool:
    """The extension decides; the MIME type is consulted only when there is no extension."""
    groups = accept_of(field)
    ext = os.path.splitext(filename or "")[1].lower()
    if ext:
        return any(ext in ACCEPT_GROUPS[g]["extensions"] for g in groups)
    ct = (content_type or "").split(";")[0].strip().lower()
    return bool(ct) and any(ct in ACCEPT_GROUPS[g]["mime"] for g in groups)


def describe_accept(field: Dict[str, Any]) -> str:
    exts: List[str] = []
    for g in accept_of(field):
        exts.extend(ACCEPT_GROUPS[g]["extensions"])
    return ", ".join(exts)


# --------------------------------------------------------------------------- references
def refs_of(text: Any) -> List[str]:
    """Root names of ``{{name}}`` / ``{{{name.path}}}`` references, in order, unique."""
    if not isinstance(text, str):
        return []
    seen: List[str] = []
    for m in _REF_RE.finditer(text):
        root = m.group(1).split(".", 1)[0].split("[", 1)[0]
        if root and root not in seen:
            seen.append(root)
    return seen


def _strings_in(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings_in(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings_in(v)


def _steps(definition: Any) -> List[Any]:
    return list(_def_get(definition, "steps") or [])


def _step_get(step: Any, key: str, default: Any = None) -> Any:
    if isinstance(step, dict):
        return step.get(key, default)
    return getattr(step, key, default)


def _step_refs(step: Any) -> List[str]:
    found: List[str] = []
    for s in _strings_in(_step_get(step, "config") or {}):
        for r in refs_of(s):
            if r not in found:
                found.append(r)
    return found


def readers_of(definition: Any, name: str) -> List[str]:
    """Ids of the steps that reference input ``name``."""
    return [_step_get(s, "id") for s in _steps(definition) if name in _step_refs(s)]


def consumer_agent_ids(definition: Any, field: str) -> List[str]:
    ids: List[str] = []
    for s in _steps(definition):
        stype = _step_get(s, "type")
        stype = getattr(stype, "value", stype)
        if stype != "agent" or field not in _step_refs(s):
            continue
        agent_id = (_step_get(s, "config") or {}).get("agent_id")
        if agent_id and agent_id not in ids:
            ids.append(agent_id)
    return ids


def implicit_inputs(definition: Any) -> List[str]:
    """Roots the entry step references that are not declared, not variables, not step outputs."""
    entry = _def_get(definition, "entry_step")
    steps = _steps(definition)
    step = next((s for s in steps if _step_get(s, "id") == entry), None)
    if step is None and steps:
        step = steps[0]
    if step is None:
        return []
    declared = {f["name"] for f in declared_fields(definition)}
    variables = set((_def_get(definition, "variables") or {}).keys())
    out: List[str] = []
    for r in _step_refs(step):
        if r in declared or r in variables or _STEP_OUTPUT_RE.match(r) or not valid_name(r):
            continue
        if r not in out:
            out.append(r)
    return out


def normalise_input_schema(
    schema: Optional[List[Dict[str, Any]]],
    steps: Optional[List[Any]] = None,
    entry_step: Optional[str] = None,
    variables: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Normalise declared fields and add each implicit entry-step reference."""
    fields: List[Dict[str, Any]] = []
    seen = set()
    for f in schema or []:
        if not isinstance(f, dict) or not valid_name(f.get("name")) or f["name"] in seen:
            continue
        f = dict(f)
        f["type"] = normalise_type(f.get("type"))
        if f["type"] == "file":
            f = normalise_file_field(f)
        fields.append(f)
        seen.add(f["name"])
    definition = {
        "input_schema": fields,
        "steps": steps or [],
        "entry_step": entry_step,
        "variables": variables or {},
    }
    for name in implicit_inputs(definition):
        fields.append({"name": name, "type": "string", "required": True, "description": "Read by the first step."})
    return fields


# --------------------------------------------------------------------------- document refs
def is_document_ref(v: Any) -> bool:
    return isinstance(v, dict) and isinstance(v.get("$document"), dict)


def document_refs(value: Any) -> List[Dict[str, Any]]:
    if is_document_ref(value):
        return [value["$document"]]
    if isinstance(value, list):
        return [v["$document"] for v in value if is_document_ref(v)]
    return []


def holds_documents(value: Any) -> bool:
    return bool(document_refs(value))


def make_ref(
    library_id: str,
    document_id: str,
    name: str,
    mime: Optional[str],
    size: Optional[int],
    upload_id: Optional[str] = None,
) -> Dict[str, Any]:
    doc: Dict[str, Any] = {
        "library_id": library_id,
        "document_id": document_id,
        "name": name,
        "mime": mime,
        "size": size,
    }
    if upload_id:
        doc["upload_id"] = upload_id
    return {"$document": doc}
