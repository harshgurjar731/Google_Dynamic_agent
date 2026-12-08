"""Tool and activity code is never written by the code model (app_settings guard + llm_routes resolver)."""
from __future__ import annotations

import pytest

from app import llm_routes
from app.app_settings import registry, store
from app.app_settings.core import coerce, excluded_model
from app.config import settings

BLOCKED = "gemini-code"
CODE_MODEL = "gemini-code-2.1"


@pytest.fixture
def guard(monkeypatch):
    monkeypatch.setattr(settings, "CODE_ROUTE_BLOCKED_MODELS", f"{BLOCKED}, other-coder")
    for role in llm_routes._ROUTES:
        for field in ("MODEL", "FALLBACK", "EFFORT", "TIMEOUT_MS"):
            monkeypatch.delenv(f"ROUTE_{role.upper()}_{field}", raising=False)
    saved = {}
    monkeypatch.setattr(store, "override", lambda key: saved.get(key))
    return saved


def _def(key):
    return next(d for d in registry.all_defs() if d.key == key)


def test_the_code_route_settings_refuse_the_code_model(guard):
    for role in llm_routes.CODE_ROLES:
        defn = _def(f"ROUTE_{role.upper()}_MODEL")
        assert defn.exclude_models == [BLOCKED, "other-coder"]
        assert defn.exclude_reason == registry.CODE_GUARD_REASON
        with pytest.raises(ValueError) as err:
            coerce(defn, CODE_MODEL)
        assert "never by the code model" in str(err.value)
        assert coerce(defn, llm_routes.PRIMARY) == llm_routes.PRIMARY


def test_other_routes_keep_free_choice(guard):
    free = [r for r in llm_routes._ROUTES if r not in llm_routes.CODE_ROLES]
    assert free, "expected at least one route that does not write code"
    for role in free:
        defn = _def(f"ROUTE_{role.upper()}_MODEL")
        assert not defn.exclude_models
        assert coerce(defn, CODE_MODEL) == CODE_MODEL


def test_nothing_is_refused_when_no_model_is_blocked(monkeypatch):
    monkeypatch.setattr(settings, "CODE_ROUTE_BLOCKED_MODELS", "")
    defn = _def("ROUTE_SPEC_AUTHOR_MODEL")
    assert not defn.exclude_models
    assert coerce(defn, CODE_MODEL) == CODE_MODEL


def test_the_resolver_replaces_a_code_model_from_the_environment(guard, monkeypatch):
    monkeypatch.setenv("ROUTE_SPEC_AUTHOR_MODEL", CODE_MODEL)
    monkeypatch.setenv("ROUTE_SPEC_AUTHOR_FALLBACK", "OTHER-CODER-1")
    route = llm_routes.route_for("spec_author")
    base = llm_routes._ROUTES["spec_author"]
    assert route.model == base.model
    assert route.fallback_model == base.fallback_model


def test_the_resolver_replaces_an_old_saved_override(guard):
    guard["ROUTE_REUSE_RESOLUTION_MODEL"] = CODE_MODEL
    assert llm_routes.route_for("reuse_resolution").model == llm_routes._ROUTES["reuse_resolution"].model


def test_the_resolver_keeps_a_general_model_override(guard, monkeypatch):
    monkeypatch.setenv("ROUTE_SPEC_AUTHOR_MODEL", "gemini-4-argon")
    route = llm_routes.route_for("spec_author")
    assert route.model == "gemini-4-argon"
    # A fallback equal to the model is swapped for the other default.
    assert route.fallback_model == llm_routes.PRIMARY
    # A route that writes no code may use the code model.
    monkeypatch.setenv("ROUTE_INPUT_SCHEMA_MODEL", CODE_MODEL)
    assert llm_routes.route_for("input_schema").model == CODE_MODEL


def test_excluded_model_matches_prefixes_case_insensitively():
    assert excluded_model("Gemini-Code-2.1", [BLOCKED])
    assert excluded_model("  gemini-code ", [BLOCKED])
    assert not excluded_model("gemini-3.8-flash", [BLOCKED])
    assert not excluded_model(CODE_MODEL, [])
    assert not excluded_model(CODE_MODEL, None)
    assert not excluded_model(None, [BLOCKED])
    assert not excluded_model(CODE_MODEL, ["", None])
