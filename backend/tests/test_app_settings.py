"""Central settings (app.app_settings): overrides, defaults, live application, persistence, validation and the model
catalog. Each test uses a fresh SettingsStore on a temporary file (conftest already points RUNTIME_SETTINGS_PATH and
MODEL_CATALOG_PATH at temporary files); the model-catalog tests use canned model lists, not the live Vertex AI list."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile

import pytest

from app import llm_routes
from app.app_settings import catalog, core, registry
from app.app_settings import store as store_mod
from app.config import Settings, resolve_agent_model, settings


def run(coro):
    return asyncio.run(coro)


def _new_store(path):
    return core.SettingsStore(registry.SECTIONS, registry.all_defs(), path, target="backend", watch=False)


@pytest.fixture
def path():
    return os.path.join(tempfile.mkdtemp(prefix="settings_"), "runtime_settings.json")


@pytest.fixture
def _clean_store(path, monkeypatch):
    """A fresh store on a temporary file, installed on its own Settings object and used as the global store."""
    store = _new_store(path)
    target = Settings()
    store.install(target)
    monkeypatch.setattr(store_mod, "_store", store)
    return store, target


# --------------------------------------------------------------------------- overrides and persistence
def test_an_override_applies_live_and_reset_restores_the_default(_clean_store):
    store, target = _clean_store
    default = target.GUIDANCE_PACK_SIZE
    assert store.update({"GUIDANCE_PACK_SIZE": "30"}) == ["GUIDANCE_PACK_SIZE"]
    assert target.GUIDANCE_PACK_SIZE == 30 and store.describe("GUIDANCE_PACK_SIZE")["source"] == "override"
    assert store.update({"GUIDANCE_PACK_SIZE": 30}) == []  # no change, no hooks
    assert store.reset(["GUIDANCE_PACK_SIZE"]) == ["GUIDANCE_PACK_SIZE"]
    assert target.GUIDANCE_PACK_SIZE == default and not store.is_overridden("GUIDANCE_PACK_SIZE")
    store.update({"GUIDANCE_PACK_SIZE": default})  # setting the baseline value stores no override
    assert not store.is_overridden("GUIDANCE_PACK_SIZE")


def test_overrides_persist_to_disk(_clean_store, path):
    store, _ = _clean_store
    store.update({"GUIDANCE_VIEW_SIZE": 8, "GUIDANCE_PROCESS_RANKING": "off"})
    saved = json.load(open(path, encoding="utf-8"))
    assert saved["version"] == 1 and saved["overrides"] == {"GUIDANCE_PROCESS_RANKING": False, "GUIDANCE_VIEW_SIZE": 8}
    reopened = _new_store(path)
    assert reopened.value("GUIDANCE_VIEW_SIZE") == 8 and reopened.value("GUIDANCE_PROCESS_RANKING") is False


def test_a_change_saved_by_another_process_is_picked_up(path):
    api, worker = _new_store(path), _new_store(path)
    api_settings, worker_settings = Settings(), Settings()
    api.install(api_settings)
    worker.install(worker_settings)
    api.update({"GUIDANCE_PACK_SIZE": 31})
    os.utime(path, (os.path.getmtime(path) + 5, os.path.getmtime(path) + 5))  # coarse file clocks
    assert worker.sync() == ["GUIDANCE_PACK_SIZE"]
    assert worker_settings.GUIDANCE_PACK_SIZE == 31
    assert worker.sync() == []  # unchanged file, nothing to do


def test_hooks_run_on_save_and_on_reset(_clean_store):
    store, _ = _clean_store
    seen = []
    store.on_change(["GUIDANCE_PACK_SIZE"], seen.append)
    store.update({"GUIDANCE_PACK_SIZE": 12, "GUIDANCE_VIEW_SIZE": 7})
    store.reset(all=True)
    assert seen == [{"GUIDANCE_PACK_SIZE": 12}, {"GUIDANCE_PACK_SIZE": settings.GUIDANCE_PACK_SIZE}]


# --------------------------------------------------------------------------- values and validation
def test_a_model_route_override_wins_over_the_code_default(_clean_store):
    store, _ = _clean_store
    base = llm_routes.route_for("spec_author")
    store.update({"ROUTE_SPEC_AUTHOR_MODEL": "gemini-custom-route", "ROUTE_SPEC_AUTHOR_EFFORT": "omit"})
    route = llm_routes.route_for("spec_author")
    assert route.model == "gemini-custom-route" and route.reasoning_effort is None
    store.reset(section="model_routes")
    assert llm_routes.route_for("spec_author") == base


def test_model_lists_round_trip_as_comma_separated_strings(_clean_store):
    store, target = _clean_store
    store.update({"AGENT_MODEL_CHOICES": "gemini-a, gemini-b,gemini-a,"})
    assert store.value("AGENT_MODEL_CHOICES") == ["gemini-a", "gemini-b"]
    assert target.AGENT_MODEL_CHOICES == "gemini-a,gemini-b"
    assert store_mod.override("AGENT_MODEL_CHOICES") == "gemini-a,gemini-b"


def test_json_settings_are_validated_and_stored_compact(_clean_store):
    store, _ = _clean_store
    store.update({"UI_NAV_LAYOUT": '[ {"group" : "Build", "items" : ["agents"]} ]'})
    assert store.value("UI_NAV_LAYOUT") == '[{"group":"Build","items":["agents"]}]'
    with pytest.raises(ValueError, match="expected valid JSON"):
        store.update({"UI_NAV_LAYOUT": "[not json"})
    for locked in ("MODEL_ALIASES", "THINKING_BUDGETS"):  # set in .env, shown read-only
        with pytest.raises(ValueError, match="only be changed in the environment"):
            store.update({locked: "{}"})


def test_validation_rejects_bad_values_and_secrets(_clean_store):
    store, _ = _clean_store
    with pytest.raises(ValueError, match="Unknown setting"):
        store.update({"NO_SUCH_SETTING": 1})
    with pytest.raises(ValueError, match="must be at least"):
        store.update({"GUIDANCE_PACK_SIZE": -1})
    with pytest.raises(ValueError, match="expected a whole number"):
        store.update({"GUIDANCE_PACK_SIZE": "2.5"})
    with pytest.raises(ValueError, match="can only be changed in the environment"):
        store.update({"GOOGLE_APPLICATION_CREDENTIALS": "/tmp/key.json"})
    described = store.describe("TEMPORAL_API_KEY")
    assert described["editable"] is False and described["value"] in ("", core.SECRET_MASK)
    assert not store.is_overridden("GUIDANCE_PACK_SIZE")  # a refused batch changes nothing


@pytest.mark.parametrize("kind, raw, expected", [
    ("bool", "yes", True), ("bool", "OFF", False), ("bool", True, True),
    ("int", "42", 42), ("int", 7.0, 7), ("float", "0.25", 0.25),
    ("enum", " b ", "b"), ("model", " gemini-x ", "gemini-x"), ("model_list", ["a", " b", "a"], ["a", "b"]),
    ("json", {"k": [1, 2]}, '{"k":[1,2]}'), ("json", "", ""), ("string", None, ""), ("secret", 5, "5"),
])
def test_coerce_handles_each_type(kind, raw, expected):
    defn = core.SettingDef(key="X", section="s", label="X", type=kind, options=["a", "b"] if kind == "enum" else None)
    assert core.coerce(defn, raw) == expected


@pytest.mark.parametrize("kind, raw, message", [
    ("bool", "maybe", "expected true or false"), ("int", True, "whole number"), ("float", "x", "expected a number"),
    ("enum", "c", "must be one of a, b"), ("model", "", "a model is required"), ("model", "none", "required"),
    ("model_list", " , ", "choose at least one model"),
])
def test_coerce_rejects_bad_values(kind, raw, message):
    defn = core.SettingDef(key="X", section="s", label="X", type=kind, options=["a", "b"] if kind == "enum" else None)
    with pytest.raises(ValueError, match=message):
        core.coerce(defn, raw)
    allow = core.SettingDef(key="Y", section="s", label="Y", type="model", allow_none=True, exclude_models=["codestral"],
                            exclude_reason="no code models")
    assert core.coerce(allow, "None") == "none"
    with pytest.raises(ValueError, match="no code models"):
        core.coerce(allow, "codestral-2")


# --------------------------------------------------------------------------- UI settings
def test_the_nav_layout_is_a_public_ui_setting(_clean_store):
    from fastapi.testclient import TestClient

    from app.main import app

    store, _ = _clean_store
    layout = [{"group": "Build", "items": ["agents", "workflows"]}]
    store.update({"UI_NAV_LAYOUT": layout})
    body = TestClient(app).get("/api/settings/public").json()
    assert json.loads(body["ui"]["UI_NAV_LAYOUT"]) == layout
    assert "UI_NAV_LAYOUT" in registry.UI_KEYS
    assert all(k.startswith("UI_") for k in body["ui"]) and set(body["ui"]) == set(registry.UI_KEYS)


def test_ui_settings_have_defaults_and_validate(_clean_store):
    store, _ = _clean_store
    assert store.value("UI_COLOR_MODE") == "light" and store.value("UI_NAV_LAYOUT") == ""
    assert store.value("UI_ACCENT") == "indigo"
    assert store.value("UI_API_TIMEOUT_SECONDS") == 120
    with pytest.raises(ValueError, match="must be one of"):
        store.update({"UI_COLOR_MODE": "purple"})
    with pytest.raises(ValueError, match="must be at least 5"):
        store.update({"UI_HEALTH_POLL_SECONDS": 1})


# --------------------------------------------------------------------------- models
def test_tier_labels_resolve_to_the_configured_models(monkeypatch):
    from app.config import MODEL_LARGE

    monkeypatch.setattr(settings, "AGENT_MODEL_LARGE", "gemini-large-pinned")
    assert resolve_agent_model("large") == "gemini-large-pinned"
    assert resolve_agent_model(MODEL_LARGE) == "gemini-large-pinned"
    assert resolve_agent_model("") == settings.DEFAULT_AGENT_MODEL
    assert resolve_agent_model(None) == settings.DEFAULT_AGENT_MODEL
    assert resolve_agent_model("not-a-model") == settings.DEFAULT_AGENT_MODEL


CANNED = {"fetched_at": "2026-12-01T00:00:00+00:00", "source": "vertex-ai", "error": None, "models": [
    {"id": "gemini-old", "aliases": ["gemini-old-latest"], "deprecation": "2020-01-01",
     "deprecation_replacement_model": "gemini-new", "capabilities": {"completion_chat": True}},
    {"id": "gemini-soon", "deprecation": "2999-01-01", "capabilities": {"completion_chat": True}},
    {"id": "gemini-new", "capabilities": {"completion_chat": True, "function_calling": True}},
    {"id": "text-embed", "capabilities": {}},
]}


@pytest.fixture
def canned_catalog(monkeypatch):
    path = os.path.join(tempfile.mkdtemp(prefix="catalog_"), "model_catalog.json")
    monkeypatch.setenv("MODEL_CATALOG_PATH", path)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(CANNED, fh)
    return path


def test_model_status_flags_deprecated_unknown_and_incapable_models(canned_catalog):
    assert catalog.model_status("gemini-new", "function_calling")["status"] == "ok"
    retired = catalog.model_status("gemini-old-latest")
    assert retired["status"] == "retired" and retired["replacement"] == "gemini-new"
    assert catalog.model_status("gemini-soon")["status"] == "deprecated"
    assert catalog.model_status("gemini-imaginary")["status"] == "unknown"
    incapable = catalog.model_status("text-embed", "chat")
    assert incapable["status"] == "incapable" and "cannot do text chat" in incapable["message"]
    assert catalog.model_status("gemini-new", data={"models": []})["status"] == "unchecked"


def test_the_review_upgrades_deprecated_models(canned_catalog, _clean_store, monkeypatch):
    from app.app_settings import tool_service

    async def unreachable():
        raise ConnectionError("tool service down")

    monkeypatch.setattr(tool_service, "get_settings", unreachable)
    store, target = _clean_store
    store.update({"DEFAULT_AGENT_MODEL": "gemini-old"})
    dry = run(catalog.review(apply=False))
    assert any(i["key"] == "DEFAULT_AGENT_MODEL" and i["status"] == "retired" for i in dry["issues"])
    assert dry["upgraded"] == [] and store.value("DEFAULT_AGENT_MODEL") == "gemini-old"
    applied = run(catalog.review(apply=True))
    assert {"target": "backend", "key": "DEFAULT_AGENT_MODEL", "from": "gemini-old", "to": "gemini-new"} \
        in applied["upgraded"]
    assert store.value("DEFAULT_AGENT_MODEL") == "gemini-new" and target.DEFAULT_AGENT_MODEL == "gemini-new"


# --------------------------------------------------------------------------- coverage of the settings page
def test_every_setting_is_described():
    for d in registry.all_defs():
        assert d.label and d.description, d.key
        assert d.section in {s.id for s in registry.SECTIONS}, d.key
        assert d.type in core.TYPES, d.key


def test_every_guidance_and_process_knowledge_setting_is_on_the_settings_page():
    keys = {d.key for d in registry.all_defs()}
    for field in Settings.model_fields:
        if field.startswith(("GUIDANCE_", "PROCESS_")):
            assert field in keys, field


def test_guidance_switches_and_weights_apply_live(_clean_store, monkeypatch):
    from app.knowledge import retrieval

    store, target = _clean_store
    monkeypatch.setattr("app.config.settings", target)
    store.update({"GUIDANCE_GOAL_WEIGHT": 9.5, "GUIDANCE_STAGE_WORDS_MAX": 2})
    assert retrieval.weight("GOAL") == 9.5 and retrieval.weight("STAGE_WORDS_MAX") == 2
    store.reset(all=True)
    assert retrieval.weight("GOAL") == settings.GUIDANCE_GOAL_WEIGHT


def test_every_numeric_setting_has_bounds_and_an_explanation():
    for d in registry.all_defs():
        if d.type in ("int", "float"):
            assert d.minimum is not None and d.maximum is not None and d.minimum <= d.maximum, d.key
            assert d.low_effect and d.high_effect, d.key
