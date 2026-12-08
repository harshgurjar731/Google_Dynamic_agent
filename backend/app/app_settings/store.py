"""The backend's single SettingsStore, its file location, change hooks, and the
helpers ``config.py`` and ``llm_routes.py`` use.

The store is built while ``app.config`` is still importing, so every import of
application code inside the hooks is lazy (and only acts if the module is already
loaded) to avoid an import cycle.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Dict, Optional

from app.app_settings.core import SettingsStore

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_store: Optional[SettingsStore] = None


def _path() -> str:
    return os.environ.get("RUNTIME_SETTINGS_PATH") or os.path.join(_BACKEND_DIR, "runtime_settings.json")


def _retarget_tool_service(values: Dict[str, Any]) -> None:
    mod = sys.modules.get("app.services.tool_resolver")
    if mod is not None and hasattr(mod, "retarget") and values.get("TOOL_SERVICE_URL"):
        mod.retarget(values["TOOL_SERVICE_URL"])


def _reset_graph(values: Dict[str, Any]) -> None:
    mod = sys.modules.get("app.services.graph_store") or sys.modules.get("app.graph_store")
    if mod is not None and hasattr(mod, "reset"):
        mod.reset()


def get_store() -> SettingsStore:
    global _store
    if _store is None:
        from app.app_settings.registry import SECTIONS, all_defs

        store = SettingsStore(SECTIONS, all_defs(), _path(), target="backend")
        store.on_change(["TOOL_SERVICE_URL"], _retarget_tool_service)
        store.on_change(["NEO4J_URI", "NEO4J_USER", "NEO4J_DATABASE"], _reset_graph)
        _store = store
    return _store


def apply_overrides(settings_obj: Any) -> None:
    get_store().install(settings_obj)


def override(key: str) -> Optional[str]:
    """A saved override as a string, or None (for readers that only know env vars)."""
    store = get_store()
    if not store.is_overridden(key):
        return None
    value = store.value(key)
    if isinstance(value, list):
        return ",".join(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    return None if value is None else str(value)
