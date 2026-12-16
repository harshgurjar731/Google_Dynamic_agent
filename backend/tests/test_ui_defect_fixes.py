"""Regression tests for the backend side of the 2026-12 UI defect review.

- The model catalog stops offering publisher models that cannot answer a plain chat
  request (speech, live audio, robotics, computer use, experiments, undescribed previews)
  and marks image and TTS models as not chat-capable (BUG-012..014).
- The public catalog flags models past their retirement date (BUG-012).
- Tracing reports why it is off instead of a generic hint (BUG-015).
"""
from __future__ import annotations

from app.app_settings import catalog
from app.observability import tracing
from app.providers.google import models_catalog


def test_specialised_and_preview_models_are_not_offered():
    for mid in (
        "gemini-2.5-flash-tts",
        "gemini-2.5-pro-tts",
        "gemini-robotics-er-2-preview-info",
        "gemini-2.5-computer-use-preview-10-2025",
        "text-embedding-large-exp-03-07",
        "gemini-3-pro-preview",
        "gemini-3.1-flash-image-preview",
        "gemini-live-2.5-flash",
        "chirp-3",
    ):
        assert not models_catalog._offerable(mid), mid
    for mid in ("gemini-3.8-flash", "gemini-4-argon", "gemini-embedding-001", "text-embedding-005"):
        assert models_catalog._offerable(mid), mid


def test_image_and_tts_models_are_not_chat_models():
    for mid in ("gemini-3.1-flash-image", "gemini-3.1-flash-lite-image", "gemini-2.5-flash-tts"):
        item = models_catalog._item(mid, models_catalog.capabilities(mid))
        assert item["capabilities"]["completion_chat"] is False, mid
    chat = models_catalog._item("gemini-3.8-flash", models_catalog.capabilities("gemini-3.8-flash"))
    assert chat["capabilities"]["completion_chat"] is True


def test_retired_flag_follows_the_retirement_date():
    assert catalog.is_retired({"deprecation": "2020-01-01"}) is True
    assert catalog.is_retired({"deprecation": "2999-01-01"}) is False
    assert catalog.is_retired({"deprecation": None}) is False


def test_tracing_reports_why_it_is_off(monkeypatch):
    monkeypatch.setattr(tracing, "_provider", None)
    monkeypatch.setattr(tracing.settings, "OBSERVABILITY_ENABLED", False, raising=False)
    assert "OBSERVABILITY_ENABLED is false" in (tracing.off_reason() or "")

    monkeypatch.setattr(tracing.settings, "OBSERVABILITY_ENABLED", True, raising=False)
    monkeypatch.setattr(tracing, "_off_reason", "No Google Cloud project is configured for the platform.")
    assert tracing.off_reason() == "No Google Cloud project is configured for the platform."
