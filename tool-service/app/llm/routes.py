"""Model routing for Tool Service jobs: which Gemini model, reasoning effort, timeout
and fallback each role uses. Every value can be overridden per role
(``ROUTE_<ROLE>_{MODEL,EFFORT,TIMEOUT_MS,FALLBACK}`` or the backend's Settings page,
which wins), and code roles refuse every model in ``CODE_ROUTE_BLOCKED_MODELS``.

Measured model choice (previous model family): the large tier took 140-191 s on a
spec job and did not answer inside 5 minutes on real build prompts; the fast tier
at high effort took 16 s with the same correct result; six small activities took
70 minutes on the large tier. So every code job runs on the fast (medium) model at
high effort, with the large model as a different-model fallback.

Build-time choice (08_google_cloud/07_configuration.md): the Gemini 2.5 family is
retired, so PRIMARY / FALLBACK / LIGHT were gemini-3.8-flash / gemini-4-argon /
gemini-3.5-flash-lite. Since 2026-12-17 the defaults are the deployed instance's
Settings: every code job and the runtime fallback run on gemini-4-neon with
gemini-4-argon as the fallback, and each call may take up to 30 minutes. NOT yet
re-measured on these models: run ``app/llm/speed.py`` benchmarks on the VM.

Dated model ids are pinned (never ``-latest``) so a model change is deliberate; the
``evals/`` set exists to catch a silent one. The client drops a rejected effort and
retries.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, replace
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

PRIMARY = "gemini-4-neon"
FALLBACK = "gemini-4-argon"
LIGHT = "gemini-3.5-flash-lite"


@dataclass(frozen=True)
class ModelRoute:
    role: str
    model: str
    reasoning_effort: Optional[str] = None
    temperature: Optional[float] = None
    timeout_ms: int = 180_000
    max_tokens: Optional[int] = None
    fallback_model: Optional[str] = None


LONG_MS = 1_800_000  # 30 minutes, the Settings page maximum

_ROUTES: Dict[str, ModelRoute] = {
    "codegen": ModelRoute("codegen", PRIMARY, "high", timeout_ms=LONG_MS, fallback_model=FALLBACK),            # G4
    "repair": ModelRoute("repair", PRIMARY, "high", timeout_ms=LONG_MS, fallback_model=FALLBACK),              # G6
    "codegen_fresh": ModelRoute("codegen_fresh", PRIMARY, "high", timeout_ms=LONG_MS, fallback_model=FALLBACK),  # G6 fresh restart
    "testplan": ModelRoute("testplan", PRIMARY, "high", timeout_ms=LONG_MS, fallback_model=FALLBACK),          # G3
    "arbiter": ModelRoute("arbiter", PRIMARY, "high", timeout_ms=LONG_MS, fallback_model=FALLBACK),            # G7
    "runtime_fallback": ModelRoute("runtime_fallback", PRIMARY, "none", temperature=0.2, timeout_ms=LONG_MS, fallback_model=FALLBACK),
}

CODE_ROLES = frozenset({"codegen", "repair", "codegen_fresh", "testplan", "arbiter"})


def excluded_code_models() -> Tuple[str, ...]:
    try:
        from app.config import settings

        return tuple(settings.code_route_blocked_models)
    except Exception:
        raw = os.environ.get("CODE_ROUTE_BLOCKED_MODELS", "")
        return tuple(m.strip() for m in raw.split(",") if m.strip())


EXCLUDED_CODE_MODELS: Tuple[str, ...] = ()  # computed live by excluded_code_models()


def _excluded(model: Optional[str]) -> bool:
    low = (model or "").strip().lower()
    return bool(low) and any(low.startswith(p.lower()) for p in excluded_code_models())


def other_model(model: str, fallback: Optional[str]) -> Optional[str]:
    if fallback and fallback != model:
        return fallback
    return PRIMARY if model == FALLBACK else FALLBACK


def _env(role: str, field: str) -> Optional[str]:
    from app.runtime_settings import override  # lazy: avoids a cycle with config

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
        logger.warning("route %s: %s is blocked for code routes; using %s", route.role, model, base.model)
        model = base.model
    if fallback and _excluded(fallback):
        logger.warning("route %s: fallback %s is blocked for code routes; using %s", route.role, fallback, base.fallback_model)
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
    return _guard_code_route(route, base)


def all_routes() -> Dict[str, ModelRoute]:
    return {role: route_for(role) for role in _ROUTES}
