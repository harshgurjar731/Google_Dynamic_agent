"""Run a deployment package's tool and activity code in-process.

When ``app/bundled_tools/registry.json`` exists this process is a deployed worker: its
dynamic tools run here under exactly the Tool Service's execution contract and the Tool
Service is never contacted. In development there is no registry and nothing here is
active. Keep in step with ``tool-service/app/services/execution_service.py`` so a step
behaves the same once deployed. The Tool Service's LLM "degraded" fallback is not
carried over: a deployed tool that fails, fails. Bundled code runs in the worker's own
process, unlike the Tool Service's sandbox.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_lock = threading.RLock()
_registry: Optional[Dict[str, Any]] = None
_modules: Dict[str, Any] = {}


def _dir() -> Path:
    custom = os.environ.get("BUNDLED_TOOLS_DIR")
    return Path(custom) if custom else Path(__file__).resolve().parents[1] / "bundled_tools"


def _load_registry() -> Dict[str, Any]:
    global _registry
    with _lock:
        if _registry is not None:
            return _registry
        path = _dir() / "registry.json"
        if not path.exists():
            _registry = {}
            return _registry
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            tools = data.get("tools") if isinstance(data, dict) else None
            _registry = tools if isinstance(tools, dict) else {}
        except Exception as exc:  # noqa: BLE001
            logger.error("Bundled tool registry %s is unreadable: %s", path, exc)
            _registry = {}
        return _registry


def enabled() -> bool:
    return bool(_load_registry())


def names() -> List[str]:
    return sorted(_load_registry())


def has(name: str) -> bool:
    return name in _load_registry()


def _entry(name: str, version: Any = None) -> Optional[Dict[str, Any]]:
    tool = _load_registry().get(name)
    if not tool:
        return None
    versions = tool.get("versions") or {}
    key = str(version if version not in (None, "") else tool.get("default_version"))
    entry = versions.get(key)
    if entry is None and version not in (None, ""):
        entry = versions.get(str(tool.get("default_version")))  # the tested, bundled version
    if entry is None:
        return None
    return {**entry, "purpose": entry.get("purpose") or tool.get("purpose"),
            "version": entry.get("version") or key}


def _function(schema: Any) -> Dict[str, Any]:
    if isinstance(schema, dict) and schema.get("type") == "function":
        return schema.get("function") or {}
    return schema if isinstance(schema, dict) else {}


def schema(name: str) -> Optional[Dict[str, Any]]:
    entry = _entry(name)
    if entry is None:
        return None
    fn = _function(entry.get("schema"))
    if not fn:
        return None
    return {"type": "function", "function": {"name": fn.get("name") or name, "description": fn.get("description") or "",
                                             "parameters": fn.get("parameters") or {"type": "object", "properties": {}}}}


def schemas() -> Dict[str, Dict[str, Any]]:
    out = {}
    for n in names():
        s = schema(n)
        if s:
            out[n] = s
    return out


# --------------------------------------------------------------------------- coercion
def _types(definition: Dict[str, Any]) -> List[str]:
    t = definition.get("type")
    if isinstance(t, list):
        return [x for x in t if x != "null"]
    return [t] if t else []


def _coerce_value(value: Any, definition: Dict[str, Any], lenient: bool) -> Any:
    if not isinstance(definition, dict):
        return value
    types = _types(definition)
    if isinstance(value, str):
        s = value.strip()
        if ("object" in types and s.startswith("{")) or ("array" in types and s.startswith("[")):
            try:
                parsed = json.loads(s)
                if ("object" in types and isinstance(parsed, dict)) or ("array" in types and isinstance(parsed, list)):
                    return parsed
            except ValueError:
                pass
        if "integer" in types or "number" in types:
            num = s.replace(",", "") if lenient else s
            try:
                f = float(num)
                if "integer" in types and f.is_integer():
                    return int(f)
                if "number" in types:
                    return int(f) if f.is_integer() and "integer" in types else f
            except ValueError:
                pass
        if lenient and "boolean" in types and s.lower() in ("true", "false"):
            return s.lower() == "true"
        if lenient and isinstance(definition.get("enum"), list):
            for option in definition["enum"]:
                if isinstance(option, str) and option.lower() == s.lower():
                    return option
        return value
    if isinstance(value, float) and value.is_integer() and "integer" in types:
        return int(value)
    if lenient and isinstance(value, (int, float)) and not isinstance(value, bool) and types == ["string"]:
        return str(value)
    if isinstance(value, dict) and "object" in types:
        return _coerce(value, definition, lenient)
    if isinstance(value, list) and "array" in types and isinstance(definition.get("items"), dict):
        return [_coerce_value(v, definition["items"], lenient) for v in value]
    return value


def _coerce(args: Dict[str, Any], schema_: Dict[str, Any], lenient: bool) -> Dict[str, Any]:
    props = (schema_ or {}).get("properties") or {}
    required = set((schema_ or {}).get("required") or [])
    out: Dict[str, Any] = {}
    for k, v in (args or {}).items():
        if v is None and k not in required:
            continue  # explicit nulls for optional parameters are dropped
        out[k] = _coerce_value(v, props.get(k) or {}, lenient) if k in props else v
    return out


def _resolve_secrets(names_: List[str], consumer: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for n in names_ or []:
        if os.environ.get(n):
            values[n] = os.environ[n]
    try:
        from app.vault import store as vault_store

        res = vault_store.resolve(names_, consumer=consumer, actor="bundled")
        values.update(res.values)
    except Exception as exc:  # noqa: BLE001 - no vault in this database
        logger.debug("vault not consulted for %s: %s", consumer, exc)
    return values


def _module(name: str, version: str, file: str) -> Any:
    key = f"{name}@{version}"
    with _lock:
        if key in _modules:
            return _modules[key]
        path = _dir() / file
        mod_name = f"bundled_{re.sub(r'[^A-Za-z0-9_]', '_', name)}_v{re.sub(r'[^0-9A-Za-z]', '_', str(version))}"
        spec = importlib.util.spec_from_file_location(mod_name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _modules[key] = module
        return module


def execute(name: str, arguments: Optional[Dict[str, Any]] = None, version: Any = None) -> Dict[str, Any]:
    entry = _entry(name, version)
    if entry is None:
        return {"error": f"Tool '{name}' is not in this deployment package — rebuild and redeploy the package from "
                         f"the platform.", "reason": "not_found"}
    fn = _function(entry.get("schema"))
    params = fn.get("parameters") or {"type": "object", "properties": {}}
    lenient = (entry.get("purpose") or "tool") != "activity"
    args = _coerce(dict(arguments or {}), params, lenient)
    missing = [r for r in (params.get("required") or []) if r not in args]
    if missing:
        return {"error": f"Tool '{name}' requires {', '.join(missing)}, which were not supplied.",
                "reason": "bad_arguments"}
    try:
        import jsonschema

        jsonschema.validate(args, params)
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001 - jsonschema.ValidationError
        path = "/".join(str(p) for p in getattr(exc, "absolute_path", []) or [])
        msg = getattr(exc, "message", str(exc))
        return {"error": f"Invalid arguments for '{name}': arguments{('/' + path) if path else ''}: {msg}",
                "reason": "bad_arguments"}
    secret_names = list(entry.get("secrets") or [])
    secret_values: Dict[str, str] = {}
    if secret_names:
        secret_values = _resolve_secrets(secret_names, consumer=f"{name}@bundled")
        args["_secrets"] = secret_values
    try:
        module = _module(name, str(entry.get("version")), entry.get("file") or f"{name}.py")
        run = getattr(module, "run", None)
        if not callable(run):
            raise AttributeError("the module defines no callable run()")
    except Exception as exc:  # noqa: BLE001
        return {"error": f"Tool '{name}' could not be loaded: {exc}", "reason": "not_registered"}
    try:
        result = run(**args)
    except Exception as exc:  # noqa: BLE001
        result = {"status": "error", "error_type": "runtime_crash", "message": f"The tool '{name}' crashed.",
                  "detail": f"{type(exc).__name__}: {exc}"}
    out_schema = entry.get("output_schema")
    if isinstance(result, dict) and result.get("status") == "success" and isinstance(out_schema, dict):
        try:
            import jsonschema

            jsonschema.validate(result.get("data"), out_schema)
        except ImportError:
            pass
        except Exception as exc:  # noqa: BLE001
            result = {"status": "error", "error_type": "contract_violation",
                      "message": f"The tool '{name}' returned data that does not match its output schema.",
                      "detail": getattr(exc, "message", str(exc))}
    try:
        json.dumps(result)
    except (TypeError, ValueError) as exc:
        result = {"status": "error", "error_type": "unexpected_error",
                  "message": f"The tool '{name}' returned a value that is not JSON.", "detail": str(exc)}
    if secret_values:
        try:
            from app.vault.redact import scrub

            result = scrub(result, secret_values)
        except Exception:  # noqa: BLE001
            pass
    return {"result": result, "tool_name": name, "version": entry.get("version")}
