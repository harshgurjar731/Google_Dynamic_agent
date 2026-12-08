"""Generic runtime-configuration engine (definitions, overrides file, resolution,
validation, live application, cross-process file watching).

Resolution order for every setting:
  1. a Settings-page override saved in ``runtime_settings.json``;
  2. the environment / ``.env`` value loaded at boot;
  3. the built-in default.
"Reset to default" removes the override.

This module imports nothing from the application: the Tool Service carries a copy
(``tool-service/app/runtime_config.py``). Keep the two identical.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

WATCH_INTERVAL_SECONDS = 2.0
SECRET_MASK = "••••••••"
TYPES = ("string", "int", "float", "bool", "enum", "model", "model_list", "secret", "json")
CATEGORIES = ("models", "tool_service", "platform", "frontend", "process", "vault", "industry")
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


@dataclass
class Section:
    id: str
    title: str
    description: str = ""
    icon: str = "settings"
    category: str = "platform"


@dataclass
class SettingDef:
    key: str
    section: str
    label: str
    description: str = ""
    type: str = "string"
    default: Any = None  # None -> the Settings field's own default
    used_in: List[str] = field(default_factory=list)
    impact: str = ""
    apply: str = "live"  # live | restart
    editable: bool = True
    options: Optional[List[str]] = None
    option_labels: Optional[Dict[str, str]] = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    unit: Optional[str] = None
    capability: Optional[str] = None
    group: Optional[str] = None
    allow_none: bool = False
    exclude_models: Optional[List[str]] = None
    exclude_reason: Optional[str] = None
    low_effect: Optional[str] = None
    high_effect: Optional[str] = None


def excluded_model(name: Any, prefixes: Optional[Iterable[str]]) -> bool:
    low = str(name or "").strip().lower()
    return any(low.startswith(p.lower()) for p in (prefixes or []) if p)


def _bounds(defn: SettingDef, value: float) -> None:
    if defn.minimum is not None and value < defn.minimum:
        raise ValueError(f"{defn.label}: must be at least {_fmt(defn.minimum)}")
    if defn.maximum is not None and value > defn.maximum:
        raise ValueError(f"{defn.label}: must be at most {_fmt(defn.maximum)}")


def _fmt(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else str(n)


def _check_model(defn: SettingDef, name: str) -> str:
    if defn.exclude_models and excluded_model(name, defn.exclude_models):
        raise ValueError(defn.exclude_reason or f"{defn.label}: {name} cannot be used here")
    return name


def coerce(defn: SettingDef, raw: Any) -> Any:
    """Validate and convert ``raw`` for ``defn``; raises ValueError with a user-facing message."""
    t = defn.type
    if t == "bool":
        if isinstance(raw, bool):
            return raw
        s = str(raw).strip().lower()
        if s in _TRUE:
            return True
        if s in _FALSE:
            return False
        raise ValueError(f"{defn.label}: expected true or false")
    if t == "int":
        if isinstance(raw, bool):
            raise ValueError(f"{defn.label}: expected a whole number")
        try:
            if isinstance(raw, float):
                if not raw.is_integer():
                    raise ValueError
                value = int(raw)
            else:
                s = str(raw).strip()
                f = float(s)
                if not f.is_integer():
                    raise ValueError
                value = int(f)
        except (TypeError, ValueError):
            raise ValueError(f"{defn.label}: expected a whole number") from None
        _bounds(defn, value)
        return value
    if t == "float":
        if isinstance(raw, bool):
            raise ValueError(f"{defn.label}: expected a number")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{defn.label}: expected a number") from None
        _bounds(defn, value)
        return value
    if t == "enum":
        s = str(raw).strip()
        if defn.options and s not in defn.options:
            raise ValueError(f"{defn.label}: must be one of {', '.join(defn.options)}")
        return s
    if t == "model":
        s = str(raw or "").strip()
        if not s:
            raise ValueError(f"{defn.label}: a model is required")
        if s.lower() == "none":
            if defn.allow_none:
                return "none"
            raise ValueError(f"{defn.label}: a model is required")
        return _check_model(defn, s)
    if t == "model_list":
        items = raw if isinstance(raw, (list, tuple)) else str(raw or "").split(",")
        out: List[str] = []
        for item in items:
            s = str(item).strip()
            if s and s not in out:
                out.append(_check_model(defn, s))
        if not out:
            raise ValueError(f"{defn.label}: choose at least one model")
        return out
    if t == "json":
        if raw is None or raw == "":
            return ""
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except ValueError:
                raise ValueError(f"{defn.label}: expected valid JSON") from None
        else:
            parsed = raw
        return json.dumps(parsed, separators=(",", ":"), sort_keys=False)
    # string / secret
    return "" if raw is None else str(raw)


def _to_attr(defn: SettingDef, value: Any) -> Any:
    """Value as stored on the Settings attribute (model lists are CSV strings)."""
    if defn.type == "model_list" and isinstance(value, list):
        return ",".join(value)
    return value


def _from_attr(defn: SettingDef, value: Any) -> Any:
    if defn.type == "model_list" and isinstance(value, str):
        return [s.strip() for s in value.split(",") if s.strip()]
    return value


class SettingsStore:
    def __init__(self, sections: Sequence[Section], defs: Sequence[SettingDef], path: str, target: str, watch: bool = True) -> None:
        self.sections = list(sections)
        self.defs: Dict[str, SettingDef] = {d.key: d for d in defs}
        self.path = path
        self.target = target
        self.watch = watch
        self._lock = threading.RLock()
        self._overrides: Dict[str, Any] = {}
        self._builtin: Dict[str, Any] = {}
        self._baseline: Dict[str, Any] = {}
        self._running: Dict[str, Any] = {}
        self._hooks: List[tuple] = []
        self._settings: Any = None
        self._mtime: Optional[float] = None
        self._thread: Optional[threading.Thread] = None
        self._read()

    # ------------------------------------------------------------------ file
    def _file_mtime(self) -> Optional[float]:
        try:
            return os.path.getmtime(self.path)
        except OSError:
            return None

    def _read(self) -> None:
        with self._lock:
            self._mtime = self._file_mtime()
            data: Dict[str, Any] = {}
            try:
                with open(self.path, "r", encoding="utf-8") as fh:
                    data = json.load(fh) or {}
            except FileNotFoundError:
                data = {}
            except Exception as exc:
                logger.warning("runtime settings file %s unreadable: %s", self.path, exc)
                data = {}
            overrides: Dict[str, Any] = {}
            for key, raw in (data.get("overrides") or {}).items():
                defn = self.defs.get(key)
                if defn is None:
                    continue
                try:
                    overrides[key] = coerce(defn, raw)
                except ValueError as exc:
                    logger.warning("ignoring saved setting %s: %s", key, exc)
            self._overrides = overrides

    def _save(self) -> None:
        with self._lock:
            payload = {"version": 1, "updated_at": datetime.now(timezone.utc).isoformat(), "overrides": self._overrides}
            folder = os.path.dirname(os.path.abspath(self.path))
            os.makedirs(folder, exist_ok=True)
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, sort_keys=True, default=str)
            os.replace(tmp, self.path)
            self._mtime = self._file_mtime()

    # ------------------------------------------------------------------ install
    def install(self, settings_obj: Any) -> None:
        with self._lock:
            self._settings = settings_obj
            fields = set(getattr(type(settings_obj), "model_fields", {}) or {})
            for key, defn in self.defs.items():
                if key in fields:
                    field_info = type(settings_obj).model_fields[key]
                    builtin = defn.default if defn.default is not None else field_info.default
                    self._builtin[key] = _from_attr(defn, builtin)
                    self._baseline[key] = _from_attr(defn, getattr(settings_obj, key))
                else:
                    self._builtin[key] = defn.default
                    env = os.environ.get(key)
                    if env is not None and env != "":
                        try:
                            self._baseline[key] = coerce(defn, env)
                        except ValueError:
                            self._baseline[key] = defn.default
                    else:
                        self._baseline[key] = defn.default
            for key, value in self._overrides.items():
                if key in fields:
                    self._set_attr(key, value)
            for key in self.defs:
                self._running[key] = self.value(key)
            if self.watch and self._thread is None:
                self._thread = threading.Thread(target=self._watch, name="settings-watch", daemon=True)
                self._thread.start()

    def _set_attr(self, key: str, value: Any) -> None:
        if self._settings is None:
            return
        defn = self.defs[key]
        try:
            setattr(self._settings, key, _to_attr(defn, value))
        except Exception as exc:
            logger.warning("could not apply setting %s: %s", key, exc)

    def on_change(self, keys: Iterable[str], fn: Callable[[Dict[str, Any]], None]) -> None:
        self._hooks.append((set(keys), fn))

    # ------------------------------------------------------------------ read
    def value(self, key: str) -> Any:
        with self._lock:
            if key in self._overrides:
                return self._overrides[key]
            if key in self._baseline:
                return self._baseline[key]
            defn = self.defs.get(key)
            return defn.default if defn else None

    def is_overridden(self, key: str) -> bool:
        with self._lock:
            return key in self._overrides

    def _source(self, key: str) -> str:
        if key in self._overrides:
            return "override"
        if self._baseline.get(key) != self._builtin.get(key):
            return "env"
        return "default"

    def describe(self, key: str) -> Dict[str, Any]:
        defn = self.defs[key]
        with self._lock:
            value = self.value(key)
            default = self._builtin.get(key, defn.default)
            secret = defn.type == "secret"
            restart_pending = defn.apply == "restart" and key in self._running and self._running[key] != value
            return {
                "key": key,
                "section": defn.section,
                "label": defn.label,
                "description": defn.description,
                "type": defn.type,
                "value": (SECRET_MASK if value else "") if secret else value,
                "default": (SECRET_MASK if default else "") if secret else default,
                "source": self._source(key),
                "overridden": key in self._overrides,
                "used_in": list(defn.used_in),
                "impact": defn.impact,
                "apply": defn.apply,
                "restart_pending": restart_pending,
                "editable": bool(defn.editable and not secret),
                "options": defn.options,
                "option_labels": defn.option_labels,
                "minimum": defn.minimum,
                "maximum": defn.maximum,
                "unit": defn.unit,
                "capability": defn.capability,
                "group": defn.group,
                "allow_none": defn.allow_none,
                "exclude_models": defn.exclude_models,
                "exclude_reason": defn.exclude_reason,
                "low_effect": defn.low_effect,
                "high_effect": defn.high_effect,
                "target": self.target,
            }

    def export(self) -> List[Dict[str, Any]]:
        out = []
        for s in self.sections:
            keys = [k for k, d in self.defs.items() if d.section == s.id]
            out.append({
                "id": s.id, "title": s.title, "description": s.description, "icon": s.icon, "category": s.category,
                "settings": [self.describe(k) for k in keys],
            })
        return out

    # ------------------------------------------------------------------ write
    def update(self, values: Dict[str, Any]) -> List[str]:
        unknown = [k for k in values if k not in self.defs]
        if unknown:
            raise ValueError(f"Unknown setting(s): {', '.join(sorted(unknown))}")
        coerced: Dict[str, Any] = {}
        for key, raw in values.items():
            defn = self.defs[key]
            if defn.type == "secret" or not defn.editable:
                raise ValueError(f"{defn.label} can only be changed in the environment (.env)")
            coerced[key] = coerce(defn, raw)
        changed: List[str] = []
        with self._lock:
            for key, value in coerced.items():
                before = self.value(key)
                if value == self._baseline.get(key):
                    self._overrides.pop(key, None)
                else:
                    self._overrides[key] = value
                if self.value(key) != before:
                    changed.append(key)
            self._save()
        self._apply_live(changed)
        return changed

    def reset(self, keys: Optional[Iterable[str]] = None, section: Optional[str] = None, all: bool = False) -> List[str]:  # noqa: A002
        with self._lock:
            if all:
                targets = list(self._overrides)
            elif section:
                targets = [k for k in self._overrides if self.defs[k].section == section]
            else:
                targets = [k for k in (keys or []) if k in self._overrides]
            for k in targets:
                self._overrides.pop(k, None)
            self._save()
        self._apply_live(targets)
        return targets

    def _apply_live(self, keys: Iterable[str]) -> None:
        keys = list(keys)
        if not keys:
            return
        fields = set(getattr(type(self._settings), "model_fields", {}) or {}) if self._settings is not None else set()
        live: Dict[str, Any] = {}
        for key in keys:
            defn = self.defs.get(key)
            if defn is None:
                continue
            value = self.value(key)
            if defn.apply == "live":
                if key in fields:
                    self._set_attr(key, value)
                self._running[key] = value
            live[key] = value
        for watched, fn in list(self._hooks):
            hit = {k: v for k, v in live.items() if k in watched}
            if hit:
                try:
                    fn(hit)
                except Exception as exc:
                    logger.warning("settings hook failed: %s", exc)

    # ------------------------------------------------------------------ watch
    def sync(self) -> List[str]:
        mtime = self._file_mtime()
        if mtime == self._mtime:
            return []
        with self._lock:
            before = {k: self.value(k) for k in self.defs}
            self._read()
            changed = [k for k in self.defs if self.value(k) != before[k]]
        self._apply_live(changed)
        return changed

    def _watch(self) -> None:
        while True:
            time.sleep(WATCH_INTERVAL_SECONDS)
            try:
                self.sync()
            except Exception as exc:
                logger.debug("settings watch: %s", exc)
