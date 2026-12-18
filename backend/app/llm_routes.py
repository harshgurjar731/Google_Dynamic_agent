"""Which Gemini model, reasoning effort, timeout and fallback each named backend model
job ("role") uses.

Each role can be overridden from the Settings page or with
``ROUTE_<ROLE>_{MODEL,EFFORT,TIMEOUT_MS,FALLBACK}`` environment variables (a saved
Settings-page override wins). Code-writing roles refuse every model listed in
``CODE_ROUTE_BLOCKED_MODELS`` (empty by default) whatever is configured.

Model ids are pinned on purpose (no ``-latest``) so a model change is deliberate.
Build-time choice (08_google_cloud/07_configuration.md): the Gemini 2.5 family is
retired, so PRIMARY / FALLBACK / LIGHT are gemini-3.8-flash / gemini-4-argon /
gemini-3.5-flash-lite. The original timings and effort choices were measured on the
previous models; re-measure on the VM (``core/model_speed.py``).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, replace
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

PRIMARY = "gemini-3.8-flash"
FALLBACK = "gemini-4-argon"
LIGHT = "gemini-3.5-flash-lite"  # defined for callers; no route uses it by default


@dataclass(frozen=True)
class ModelRoute:
    role: str
    model: str
    reasoning_effort: Optional[str] = None
    timeout_ms: int = 120000
    temperature: Optional[float] = None
    fallback_model: Optional[str] = None


def _r(role: str, effort: Optional[str], seconds: int) -> ModelRoute:
    return ModelRoute(role=role, model=PRIMARY, reasoning_effort=effort, timeout_ms=seconds * 1000, fallback_model=FALLBACK)


# The deployed instance's Settings (2026-12-17): the request, policy, reuse and spec
# revision jobs run on Gemini 4 Neon, and the long jobs may take up to 30 minutes.
NEON = "gemini-4-neon"
LONG = 1800

_ROUTES: Dict[str, ModelRoute] = {
    r.role: r
    for r in (
        replace(_r("need_normalise", None, LONG), model=NEON),
        replace(_r("policy_gate", "high", LONG), model=NEON),
        replace(_r("reuse_resolution", None, 120), model=NEON),
        _r("spec_author", "high", LONG),
        replace(_r("spec_revision", "high", LONG), model=NEON),
        _r("capability_gap", "high", 180),
        _r("prerequisite_analysis", None, 120),
        _r("input_schema", "high", LONG),
        _r("workflow_revision", "high", 240),
        _r("database_query", "high", 180),
        _r("argument_wiring", "high", 180),
    )
}

CODE_ROLES = frozenset({
    "need_normalise", "policy_gate", "reuse_resolution", "spec_author", "spec_revision", "capability_gap", "workflow_revision",
})


def excluded_code_models() -> Tuple[str, ...]:
    """``CODE_ROUTE_BLOCKED_MODELS`` as prefixes (empty by default)."""
    try:
        from app.config import settings

        return tuple(settings.code_route_blocked_models)
    except Exception:
        raw = os.environ.get("CODE_ROUTE_BLOCKED_MODELS", "")
        return tuple(m.strip() for m in raw.split(",") if m.strip())


# Kept as a name for readers of the original module; computed live from settings.
EXCLUDED_CODE_MODELS: Tuple[str, ...] = ()


def _excluded(model: Optional[str]) -> bool:
    low = (model or "").strip().lower()
    return bool(low) and any(low.startswith(p.lower()) for p in excluded_code_models())


def other_model(model: str, fallback: Optional[str]) -> Optional[str]:
    if fallback and fallback != model:
        return fallback
    return PRIMARY if model == FALLBACK else FALLBACK


def _env(role: str, field: str) -> Optional[str]:
    from app.app_settings.store import override  # lazy: avoids a cycle with app_settings

    key = f"ROUTE_{role.upper()}_{field}"
    value = override(key)
    if value is None or str(value).strip() == "":
        value = os.environ.get(key)
    if value is None or str(value).strip() == "":
        return None
    return str(value).strip()


def _guard_code_route(route: ModelRoute, base: ModelRoute) -> ModelRoute:
    if route.role not in CODE_ROLES:
        return route
    model, fallback = route.model, route.fallback_model
    if _excluded(model):
        logger.warning("route %s: %s is blocked for code-writing routes; using %s", route.role, model, base.model)
        model = base.model
    if fallback and _excluded(fallback):
        logger.warning("route %s: fallback %s is blocked for code-writing routes; using %s", route.role, fallback, base.fallback_model)
        fallback = base.fallback_model
    return replace(route, model=model, fallback_model=fallback)


def route_for(role: str) -> ModelRoute:
    base = _ROUTES.get(role)
    if base is None:
        raise KeyError(f"No model route for role '{role}'")
    route = base
    model = _env(role, "MODEL")
    if model:
        route = replace(route, model=model)
    effort = _env(role, "EFFORT")
    if effort:
        route = replace(route, reasoning_effort=None if effort.lower() == "omit" else effort.lower())
    timeout = _env(role, "TIMEOUT_MS")
    if timeout:
        route = replace(route, timeout_ms=int(timeout))
    fallback = _env(role, "FALLBACK")
    if fallback:
        route = replace(route, fallback_model=None if fallback.lower() == "none" else fallback)
    route = _guard_code_route(route, base)
    if route.fallback_model and route.fallback_model == route.model:
        route = replace(route, fallback_model=other_model(route.model, route.fallback_model))
    return route


def all_routes() -> Dict[str, ModelRoute]:
    return {role: route_for(role) for role in _ROUTES}


def extract_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for chunk in content:
            ctype = chunk.get("type") if isinstance(chunk, dict) else getattr(chunk, "type", None)
            if ctype == "thinking":
                continue
            text = chunk.get("text") if isinstance(chunk, dict) else getattr(chunk, "text", None)
            if text:
                out.append(text)
        return "".join(out)
    return str(content)
