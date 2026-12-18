"""Regression tests for the 2026-12-17 model-settings review.

- The model table names every current Google model with its real id, name and Google's
  description, and says what each is for (chat, image, embedding).
- Every model setting says what it uses a model for, so its picker lists only models
  that can do that job.
- A catalog cached by an older build is shown with the current names and kinds.
- "Review model settings" proposes a fitting model for unknown and unsuitable ones
  (and auto-upgrade still applies only Google's named replacements).
- The public config gives pickers names and descriptions; prompts no longer steer new
  agents to retired 2.5 models.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile

import pytest

from app.app_settings import catalog, registry
from app.providers.google import models_catalog

CURRENT_CHAT = ("gemini-4-carbon", "gemini-4-argon", "gemini-4-neon", "gemini-4-hydrogen",
                "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash",
                "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")


def run(coro):
    return asyncio.run(coro)


def _cards():
    return {mid: models_catalog._item(mid, caps) for mid, caps in models_catalog._table().items()}


def test_every_model_in_the_table_has_a_name_description_and_kind():
    cards = _cards()
    for mid in CURRENT_CHAT:
        assert mid in cards, mid
    for mid, card in cards.items():
        assert card["name"] and card["name"] != mid, mid
        assert card["description"], mid
        assert card["kind"] in ("chat", "image", "embedding"), mid
    # Tier badges follow the default tier models (config.AGENT_MODEL_LARGE/MEDIUM/SMALL).
    from app.config import Settings

    defaults = Settings()
    assert cards[defaults.AGENT_MODEL_LARGE]["tier"] == "large"
    assert cards[defaults.AGENT_MODEL_MEDIUM]["tier"] == "medium"
    assert cards[defaults.AGENT_MODEL_SMALL]["tier"] == "small"
    assert sum(1 for c in cards.values() if c["tier"]) == 3


def test_kinds_set_the_capability_flags():
    cards = _cards()
    chat, image, embed = cards["gemini-3.8-flash"], cards["gemini-3.1-flash-image"], cards["gemini-embedding-001"]
    assert chat["capabilities"]["completion_chat"] and chat["capabilities"]["function_calling"]
    assert not chat["capabilities"]["embedding"] and not chat["capabilities"]["image_generation"]
    assert image["capabilities"]["image_generation"] and not image["capabilities"]["completion_chat"]
    assert embed["capabilities"]["embedding"] and not embed["capabilities"]["completion_chat"]
    # An image model whose id has no "-image" is still an image model.
    assert cards["gemini-nano-banana-2.1"]["kind"] == "image"
    assert cards["gemini-nano-banana-3"]["kind"] == "image"
    assert cards["gemini-embedding-2"]["kind"] == "embedding"
    # ...also when Vertex reports a Nano Banana model the table does not describe.
    assert models_catalog.kind_of("gemini-nano-banana-9", {}) == "image"


def test_video_and_speech_models_are_not_offered_as_chat():
    for mid in ("gemini-omni-1.2-flash", "gemini-3.5-transcribe", "gemini-3.1-pro-preview-customtools"):
        assert not models_catalog._offerable(mid), mid


def test_the_table_lists_best_models_first_inside_each_kind():
    ordered = [mid for mid, card in sorted(_cards().items(), key=lambda kv: kv[1]["order"])]
    assert ordered.index("gemini-4-argon") < ordered.index("gemini-3.8-flash") < ordered.index("gemini-2.5-pro")


def test_every_model_setting_says_what_it_uses_the_model_for():
    defs = {d.key: d for d in registry.all_defs()}
    models = [d for d in defs.values() if d.type in ("model", "model_list")]
    assert models
    for d in models:
        assert d.capability in catalog.CAPABILITY_FLAGS, d.key
    assert defs["IMAGE_MODEL"].capability == "image_generation"
    assert defs["KNOWLEDGE_EMBED_MODEL"].type == "model" and defs["KNOWLEDGE_EMBED_MODEL"].capability == "embedding"
    assert defs["RAG_EMBEDDING_MODEL"].type == "model" and defs["RAG_EMBEDDING_MODEL"].capability == "embedding"
    assert defs["OCR_FALLBACK_MODEL"].capability == "ocr"
    assert defs["DEFAULT_AGENT_MODEL"].capability == "function_calling"


@pytest.fixture
def old_cache(monkeypatch):
    """A list cached by the previous build: no kind, no description, ids as names."""
    path = os.path.join(tempfile.mkdtemp(prefix="catalog_"), "model_catalog.json")
    monkeypatch.setenv("MODEL_CATALOG_PATH", path)
    data = {"fetched_at": "2026-12-10T00:00:00+00:00", "source": "vertex-ai", "error": None, "models": [
        {"id": "gemini-3.8-flash", "name": "gemini-3.8-flash", "description": "", "aliases": ["medium"],
         "capabilities": {"completion_chat": True}},
        {"id": "gemini-embedding-001", "name": "gemini-embedding-001", "description": "",
         "capabilities": {"completion_chat": False}},
        {"id": "gemini-undescribed", "name": "Gemini Undescribed", "description": "From Vertex.",
         "capabilities": {"completion_chat": True, "function_calling": True}},
    ]}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return path


def test_an_old_cache_is_shown_with_current_names_and_kinds(old_cache):
    cards = catalog.index()
    assert cards["gemini-3.8-flash"]["name"] == "Gemini 3.8 Flash"
    assert cards["gemini-3.8-flash"]["description"]
    assert cards["gemini-embedding-001"]["capabilities"]["embedding"] is True
    assert cards["gemini-undescribed"]["description"] == "From Vertex."
    assert "gemini-4-argon" in cards  # described models the cache lacked are listed too


def test_embedding_settings_accept_resource_paths(old_cache):
    # gemini-embedding-001 has a 2028 retirement date: still offered, flagged as deprecated.
    st = catalog.model_status("publishers/google/models/gemini-embedding-001", "embedding")
    assert st["status"] == "deprecated" and st["date"] == "2028-05-20"
    bad = catalog.model_status("gemini-3.8-flash", "embedding")
    assert bad["status"] == "incapable" and "embeddings" in bad["message"]
    wrong_kind = catalog.model_status("gemini-embedding-001", "chat")
    assert "embedding model" in wrong_kind["message"]


def test_suggest_prefers_the_default_then_the_best_fitting_model(old_cache):
    assert catalog.suggest("chat", "gemini-3.8-flash") == "gemini-3.8-flash"
    assert catalog.suggest("chat", "gemini-2.5-pro") == "gemini-4-carbon"
    assert catalog.suggest("embedding", None) == "gemini-embedding-001"
    assert catalog.suggest("image_generation", None) == "gemini-3.1-flash-image"


def test_the_review_suggests_a_fitting_model_but_never_auto_applies_it(old_cache, monkeypatch, tmp_path):
    from app.app_settings import core, tool_service
    from app.app_settings import store as store_mod
    from app.config import Settings

    async def unreachable():
        raise ConnectionError("tool service down")

    monkeypatch.setattr(tool_service, "get_settings", unreachable)
    store = core.SettingsStore(registry.SECTIONS, registry.all_defs(), str(tmp_path / "runtime_settings.json"),
                               target="backend", watch=False)
    store.install(Settings())
    monkeypatch.setattr(store_mod, "_store", store)
    store.update({"IMAGE_MODEL": "gemini-3.8-flash", "CHAT_DEFAULT_MODEL": "gemini-imaginary"})
    review = run(catalog.review(apply=True))
    by_key = {i["key"]: i for i in review["issues"]}
    assert by_key["IMAGE_MODEL"]["status"] == "incapable"
    assert by_key["IMAGE_MODEL"]["replacement"] == "gemini-3.1-flash-image" and by_key["IMAGE_MODEL"]["suggested"]
    assert by_key["CHAT_DEFAULT_MODEL"]["status"] == "unknown" and by_key["CHAT_DEFAULT_MODEL"]["replacement"]
    assert store.value("IMAGE_MODEL") == "gemini-3.8-flash"  # suggestions are not auto-applied


def test_the_public_config_names_and_describes_models(old_cache):
    from app.routes import settings as routes

    body = run(routes.public_config())
    cat = {m["id"]: m for m in body["models"]["catalog"]}
    assert cat["gemini-4-argon"]["name"] == "Gemini 4 Argon" and cat["gemini-4-argon"]["description"]
    assert cat["gemini-3.1-flash-image"]["kind"] == "image"
    labels = {c["value"]: c["label"] for c in body["models"]["choices"]}
    assert labels.get("gemini-3.8-flash") in (None, "Gemini 3.8 Flash")
    assert body["models"]["moderation_model"]


def test_prompts_do_not_steer_new_agents_to_retired_models():
    from app import prompts, prompts_decisions

    for text in (prompts._MODEL_SELECTION_TABLE, prompts_decisions.MODEL_SELECTION_SYSTEM_PROMPT):
        assert "gemini-2.5" not in text
        assert "gemini-4-argon" in text and "gemini-3.8-flash" in text and "gemini-3.5-flash-lite" in text


def test_saved_agent_choices_reach_the_public_config_as_ids(old_cache, monkeypatch, tmp_path):
    """A Settings-page save stores AGENT_MODEL_CHOICES as a list; the public config gave
    "['gemini-4-argon'" and similar broken ids from str(list) (VM, 2026-12-17)."""
    from app.app_settings import core
    from app.app_settings import store as store_mod
    from app.config import Settings
    from app.routes import settings as routes

    store = core.SettingsStore(registry.SECTIONS, registry.all_defs(), str(tmp_path / "runtime_settings.json"),
                               target="backend", watch=False)
    store.install(Settings())
    monkeypatch.setattr(store_mod, "_store", store)
    store.update({"AGENT_MODEL_CHOICES": ["gemini-4-argon", "gemini-3.7-flash"]})
    body = run(routes.public_config())
    assert [c["value"] for c in body["models"]["choices"]] == ["gemini-4-argon", "gemini-3.7-flash"]
    assert [c["label"] for c in body["models"]["choices"]] == ["Gemini 4 Argon", "Gemini 3.7 Flash"]


# The deployed instance's Settings page (2026-12-17) are the code defaults.
DEPLOYED_DEFAULTS = {
    "ORCHESTRATOR_MODEL": "gemini-4-neon",
    "DEFAULT_AGENT_MODEL": "gemini-4-argon",
    "AGENT_FALLBACK_MODEL": "gemini-4-neon",
    "AGENT_MODEL_LARGE": "gemini-4-neon",
    "AGENT_MODEL_MEDIUM": "gemini-4-argon",
    "AGENT_MODEL_SMALL": "gemini-3.8-flash",
    "AGENT_MODEL_REASONING": "gemini-4-neon",
    "AGENT_MODEL_CHOICES": "gemini-4-argon,gemini-3.8-flash,gemini-3.5-flash-lite,gemini-4-hydrogen,gemini-4-neon,gemini-3.7-flash",
    "RAG_EXTRACTION_MODEL": "gemini-4-neon",
    "LLM_DEFAULT_TIMEOUT_MS": 1800000,
    "CODING_MODEL": "gemini-4-neon",
    "TOOL_SERVICE_WAIT_SECONDS": 242.3,
    "WORKFLOW_MAX_STEPS": 71,
    "WORKFLOW_STEP_TIMEOUT": 592,
    "MODERATION_MODEL": "gemini-4-argon",
    "INDUSTRY_SOURCE_MAX_MB": 500,
    "CHAT_DEFAULT_MODEL": "gemini-4-argon",
}


def test_the_deployed_settings_are_the_code_defaults(monkeypatch):
    from app.config import Settings

    for key in DEPLOYED_DEFAULTS:
        monkeypatch.delenv(key, raising=False)
    s = Settings(_env_file=None)
    for key, value in DEPLOYED_DEFAULTS.items():
        assert getattr(s, key) == value, key
    defs = {d.key: d for d in registry.all_defs()}
    assert defs["UI_ACCENT"].default == "indigo" and defs["UI_COLOR_MODE"].default == "light"


def test_the_deployed_route_settings_are_the_route_defaults():
    from app import llm_routes

    r = llm_routes._ROUTES
    for role in ("need_normalise", "policy_gate", "reuse_resolution", "spec_revision"):
        assert r[role].model == "gemini-4-neon", role
    for role in ("need_normalise", "policy_gate", "spec_author", "spec_revision", "input_schema"):
        assert r[role].timeout_ms == 1_800_000, role
    assert r["policy_gate"].reasoning_effort == "high"
    assert r["reuse_resolution"].timeout_ms == 120_000 and r["capability_gap"].model == "gemini-3.8-flash"
    assert all(route.fallback_model == "gemini-4-argon" for route in r.values())


def test_the_approved_models_seed_allows_every_default_choice():
    from app.config import Settings
    from app.rules import seed

    approved = set(seed.defaults_for("agent.approved_models")["params"]["models"])
    s = Settings(_env_file=None)
    assert set(s.agent_model_choices) <= approved
    assert {s.AGENT_MODEL_LARGE, s.AGENT_MODEL_MEDIUM, s.AGENT_MODEL_SMALL, s.DEFAULT_AGENT_MODEL,
            s.AGENT_FALLBACK_MODEL, s.AGENT_MODEL_REASONING} <= approved
