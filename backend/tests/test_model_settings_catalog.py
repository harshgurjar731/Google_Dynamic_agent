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
    assert cards["gemini-4-argon"]["tier"] == "large"
    assert cards["gemini-3.8-flash"]["tier"] == "medium"
    assert cards["gemini-3.5-flash-lite"]["tier"] == "small"


def test_kinds_set_the_capability_flags():
    cards = _cards()
    chat, image, embed = cards["gemini-3.8-flash"], cards["gemini-3.1-flash-image"], cards["gemini-embedding-001"]
    assert chat["capabilities"]["completion_chat"] and chat["capabilities"]["function_calling"]
    assert not chat["capabilities"]["embedding"] and not chat["capabilities"]["image_generation"]
    assert image["capabilities"]["image_generation"] and not image["capabilities"]["completion_chat"]
    assert embed["capabilities"]["embedding"] and not embed["capabilities"]["completion_chat"]
    # An image model whose id has no "-image" is still an image model.
    assert cards["gemini-nano-banana-2.1"]["kind"] == "image"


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
