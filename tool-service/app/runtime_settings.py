"""The Tool Service's settings as the backend's Settings page shows them: sections,
definitions, per-route model settings, effect texts, and the store persisted to
``db/runtime_settings.json`` (in the ``tool-db`` volume, so changes survive a
rebuild and reach every worker within a couple of seconds).

Every int and float setting needs an ``EFFECTS`` entry (a test enforces it).
``GOOGLE_APPLICATION_CREDENTIALS`` is a secret, not editable; unset means the VM's
attached service account.
"""
from __future__ import annotations

import os
from dataclasses import replace
from typing import Dict, List, Optional, Tuple

from app.runtime_config import Section, SettingDef, SettingsStore

_SERVICE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SECTIONS: List[Section] = [
    Section("ts_model_routes", "Tool Service model routes", "Model, effort, timeout and fallback for each Tool Service job.", "route", "tool_service"),
    Section("ts_synthesis", "Tool synthesis", "How tools and activities are written, checked and repaired.", "wrench", "tool_service"),
    Section("ts_runtime", "Tool runtime & sandbox", "How generated tools run.", "box", "tool_service"),
]


def _d(key: str, section: str, label: str, description: str, type: str = "string", **kw) -> SettingDef:  # noqa: A002
    return SettingDef(key=key, section=section, label=label, description=description, type=type, **kw)


DEFS: List[SettingDef] = [
    _d("TOOL_MODEL_MAX_ATTEMPTS", "ts_synthesis", "Attempts per model", "Transport retries on one model before the fallback is tried.", "int",
       minimum=1, maximum=10, impact="More attempts ride out rate limits but delay the fallback.", used_in=["tool-service/app/llm/client.py"]),
    _d("TOOL_MODEL_HEDGE_SECONDS", "ts_synthesis", "Hedge delay", "After this long the fallback model is also asked; 0 never hedges.", "int",
       minimum=0, maximum=600, unit="s", impact="Shorter hedges answer sooner and cost more.", used_in=["tool-service/app/llm/client.py"]),
    _d("TOOL_SYNTHESIS_MAX_ATTEMPTS", "ts_synthesis", "Generate and repair passes", "Generate and repair passes per synthesis job.", "int",
       minimum=1, maximum=20, impact="More passes fix more tools and take longer.", used_in=["tool-service/app/synthesis/build.py"]),
    _d("SYNTHESIS_WALL_CLOCK_SECONDS", "ts_synthesis", "Time per job", "Hard time budget for one synthesis job.", "int",
       minimum=60, maximum=7200, unit="s", impact="Longer budgets let slow models finish.", used_in=["tool-service/app/synthesis/jobs.py"]),
    _d("SYNTHESIS_WORKERS", "ts_synthesis", "Concurrent jobs", "Synthesis jobs run at the same time.", "int", minimum=1, maximum=16, apply="restart",
       impact="More workers build faster and load the models more.", used_in=["tool-service/app/synthesis/jobs.py"]),
    _d("SYNTHESIZE_WAIT_SECONDS", "ts_synthesis", "Blocking wait", "How long POST /synthesize waits before answering 202 with a job id.", "int",
       minimum=1, maximum=170, unit="s", impact="Keep below the backend's 180 s HTTP timeout.", used_in=["tool-service/app/main.py"]),
    _d("STRICT_ACTIVITY_SPEC", "ts_synthesis", "Strict activity specs", "Activities must carry an output schema and worked examples.", "bool",
       impact="Catches wrong activities early.", used_in=["tool-service/app/synthesis/spec.py"]),
    _d("ORACLE_ARBITRATION", "ts_synthesis", "Oracle arbitration", "When code and an example disagree, an independent implementation decides.", "bool",
       impact="Fewer good tools rejected for a wrong example.", used_in=["tool-service/app/synthesis/verifiers.py"]),
    _d("ORACLE_AUTOCORRECT", "ts_synthesis", "Correct examples", "When the oracle and the code agree against an example, the example is corrected.", "bool",
       impact="Wrong examples are fixed and reported.", used_in=["tool-service/app/synthesis/verifiers.py"]),
    _d("AUTO_APPROVE_DYNAMIC_TOOLS", "ts_synthesis", "Approve generated tools", "Approve generated tools without a review.", "bool",
       impact="Off in shared environments.", used_in=["tool-service/app/synthesis/finalize.py"]),
    _d("TOOL_RUNTIME_FALLBACK", "ts_runtime", "Runtime fallback", "A labelled model-written answer when an agent tool fails (never for activities).", "bool",
       impact="Keeps conversations going; answers are marked degraded.", used_in=["tool-service/app/services/llm_fallback.py"]),
    _d("SECRETS_ALLOWLIST", "ts_runtime", "Secrets allowlist", "Comma-separated environment variables a tool may receive when its spec names them.",
       impact="Only listed secrets ever reach tool code.", used_in=["tool-service/app/services/executor.py"]),
    _d("SANDBOX_TIMEOUT_SECONDS", "ts_runtime", "Sandbox timeout", "Longest one tool run may take.", "int", minimum=1, maximum=600, unit="s",
       impact="Longer timeouts allow heavier tools.", used_in=["tool-service/app/services/sandbox.py"]),
    _d("SANDBOX_MEMORY_MB", "ts_runtime", "Sandbox memory", "Memory limit of one tool run.", "int", minimum=64, maximum=8192, unit="MB",
       impact="More memory allows larger data.", used_in=["tool-service/app/services/sandbox.py"]),
    _d("SANDBOX_USER", "ts_runtime", "Sandbox user", "Unprivileged user tool code runs as.", apply="restart", editable=False,
       used_in=["tool-service/app/services/sandbox.py"]),
    _d("DYNAMIC_TOOLS_DIR", "ts_runtime", "Tools folder", "Where generated tool modules are stored.", apply="restart", editable=False,
       used_in=["tool-service/app/services/registry.py"]),
    _d("DATABASE_URL", "ts_runtime", "Database", "Tool Service database URL.", apply="restart", editable=False, used_in=["tool-service/app/database.py"]),
    _d("GOOGLE_APPLICATION_CREDENTIALS", "ts_runtime", "Google credentials", "Service-account key file; unset uses the attached service account.",
       "secret", apply="restart", editable=False, used_in=["tool-service/app/llm/google_genai.py"]),
]

EFFECTS: Dict[str, Tuple[str, str]] = {
    "TOOL_MODEL_MAX_ATTEMPTS": ("A rate limit moves straight to the fallback model.", "Rate limits are retried many times before the fallback."),
    "TOOL_MODEL_HEDGE_SECONDS": ("Never hedges: a slow model is waited on.", "The fallback is asked only after ten minutes."),
    "TOOL_SYNTHESIS_MAX_ATTEMPTS": ("One pass: a failing tool is not repaired.", "Many repair passes; builds can take long."),
    "SYNTHESIS_WALL_CLOCK_SECONDS": ("Jobs are cut off after a minute.", "A stuck job can run for two hours."),
    "SYNTHESIS_WORKERS": ("One tool is built at a time.", "Many builds compete for models and CPU."),
    "SYNTHESIZE_WAIT_SECONDS": ("The backend gets a job id almost at once and polls.", "The backend waits close to its own timeout."),
    "SANDBOX_TIMEOUT_SECONDS": ("Tools must finish within a second.", "A stuck tool holds a sandbox for ten minutes."),
    "SANDBOX_MEMORY_MB": ("Tools get very little memory.", "Tools may use up to 8 GB."),
}
ROUTE_TIMEOUT_EFFECT = ("The job is cut off quickly and falls back or fails.", "A stuck call holds the build for up to 30 minutes.")

_EFFORT_OPTIONS = ["high", "medium", "low", "none", "omit"]
_ROUTE_JOBS: Dict[str, Tuple[str, str, str]] = {
    "codegen": ("Code generation (G4)", "Writes the tool or activity module.", "tool-service/app/synthesis/build.py"),
    "repair": ("Repair (G6)", "Fixes a module that failed its tests.", "tool-service/app/synthesis/build.py"),
    "codegen_fresh": ("Fresh rewrite (G6)", "Writes the module again from scratch after repairs stall.", "tool-service/app/synthesis/build.py"),
    "testplan": ("Test plan (G3)", "Writes the tests a module must pass.", "tool-service/app/synthesis/testplan.py"),
    "arbiter": ("Arbiter (G7)", "Independent reference implementation that settles code-versus-example disagreements.", "tool-service/app/synthesis/verifiers.py"),
    "runtime_fallback": ("Runtime fallback", "Writes a labelled degraded answer when an agent tool fails.", "tool-service/app/services/llm_fallback.py"),
}
CODE_GUARD_REASON = "Tool and activity code is written by the general reasoning models chosen here, never by the code model."


def _code_guard(role: str) -> Dict[str, object]:
    from app.llm import routes

    if role not in routes.CODE_ROLES:
        return {}
    blocked = list(routes.excluded_code_models())
    return {"exclude_models": blocked, "exclude_reason": CODE_GUARD_REASON} if blocked else {}


def _route_defs() -> List[SettingDef]:
    from app.llm import routes

    out: List[SettingDef] = []
    for role, base in routes._ROUTES.items():
        title, job, where = _ROUTE_JOBS.get(role, (role, "", "tool-service/app/llm/routes.py"))
        prefix = f"ROUTE_{role.upper()}"
        used = [where, "tool-service/app/llm/routes.py"]
        out.append(_d(f"{prefix}_MODEL", "ts_model_routes", "Model", job, "model", default=base.model, capability="chat", group=title, used_in=used, **_code_guard(role)))
        out.append(_d(f"{prefix}_EFFORT", "ts_model_routes", "Reasoning effort", "Thinking effort; 'omit' sends none.", "enum",
                      default=base.reasoning_effort or "omit", options=list(_EFFORT_OPTIONS), group=title, used_in=used))
        out.append(_d(f"{prefix}_TIMEOUT_MS", "ts_model_routes", "Timeout", "Longest one call may take.", "int", default=base.timeout_ms,
                      minimum=5000, maximum=1800000, unit="ms", group=title, used_in=used,
                      low_effect=ROUTE_TIMEOUT_EFFECT[0], high_effect=ROUTE_TIMEOUT_EFFECT[1]))
        out.append(_d(f"{prefix}_FALLBACK", "ts_model_routes", "Fallback model", "Model tried when the main one fails; 'none' disables it.", "model",
                      default=base.fallback_model or "none", allow_none=True, capability="chat", group=title, used_in=used, **_code_guard(role)))
    return out


def all_defs() -> List[SettingDef]:
    out = []
    for d in DEFS + _route_defs():
        eff = EFFECTS.get(d.key)
        if eff and not (d.low_effect or d.high_effect):
            d = replace(d, low_effect=eff[0], high_effect=eff[1])
        out.append(d)
    return out


_store: Optional[SettingsStore] = None


def _path() -> str:
    return os.environ.get("RUNTIME_SETTINGS_PATH") or os.path.join(_SERVICE_DIR, "db", "runtime_settings.json")


def get_store() -> SettingsStore:
    global _store
    if _store is None:
        _store = SettingsStore(SECTIONS, all_defs(), _path(), target="tool_service")
    return _store


def apply_overrides(settings_obj) -> None:
    get_store().install(settings_obj)


def override(key: str) -> Optional[str]:
    store = get_store()
    if not store.is_overridden(key):
        return None
    value = store.value(key)
    if isinstance(value, list):
        return ",".join(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    return None if value is None else str(value)
