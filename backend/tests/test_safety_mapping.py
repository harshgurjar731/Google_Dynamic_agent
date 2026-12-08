"""Guardrail mapping and enforcement (``providers/google/safety.py``).

The classifier and Model Armor are faked; the category lists come from
``services/agent_service.py`` when it is importable (later phase), otherwise from a
fixed stand-in."""
from __future__ import annotations

import asyncio
import importlib.util

import pytest

from app.providers.google import safety

V1 = ["sexual", "hate_and_discrimination", "violence_and_threats", "dangerous_and_criminal_content", "selfharm", "health", "financial", "law", "pii"]
V2 = V1[:3] + ["dangerous", "criminal", "selfharm", "health", "financial", "law", "pii", "jailbreaking"]


@pytest.fixture(autouse=True)
def categories(monkeypatch):
    safety.clear_cache()
    if importlib.util.find_spec("app.services.agent_service") is None:
        monkeypatch.setattr(safety, "known_categories", lambda v2: list(V2 if v2 else V1))
    yield


def guard(thresholds=None, action="block", ignore=False, v2=True, block_on_error=None):
    key = "moderation_llm_v2" if v2 else "moderation_llm_v1"
    g = {key: {"model_name": "ignored", "custom_category_thresholds": thresholds or {}, "ignore_other_categories": ignore, "action": action}}
    if block_on_error is not None:
        g["block_on_error"] = block_on_error
    return [g]


def fake_scores(monkeypatch, scores, armor=None, fail=False):
    calls = []

    async def score(ctx, text, cats):
        calls.append(list(cats))
        if fail:
            raise RuntimeError("classifier down")
        return {c: scores.get(c, 0.0) for c in cats}

    async def armor_fn(ctx, text, direction):
        return dict(armor or {})

    monkeypatch.setattr(safety, "score", score)
    monkeypatch.setattr(safety, "_model_armor", armor_fn)
    return calls


def run(coro):
    return asyncio.run(coro)


def test_threshold_one_never_blocks(monkeypatch):
    calls = fake_scores(monkeypatch, {"sexual": 1.0})
    v = run(safety.screen_input(None, guard({"sexual": 1.0}, ignore=True), "text"))
    assert not v.blocked
    assert calls == []  # nothing left to classify


def test_missing_category_uses_default_threshold(monkeypatch):
    fake_scores(monkeypatch, {"pii": 0.55})
    v = run(safety.screen_input(None, guard({"sexual": 0.9}), "my ssn is ..."))
    assert v.blocked and v.categories_hit == ["pii"]  # default 0.5


def test_ignore_other_categories(monkeypatch):
    calls = fake_scores(monkeypatch, {"pii": 0.99, "sexual": 0.1})
    v = run(safety.screen_input(None, guard({"sexual": 0.5}, ignore=True), "text"))
    assert not v.blocked
    assert calls == [["sexual"]]


def test_action_none_records_but_does_not_block(monkeypatch):
    fake_scores(monkeypatch, {"law": 0.9})
    v = run(safety.screen_output(None, guard({"law": 0.2}, action="none"), "text"))
    assert not v.blocked
    assert v.scores["law"] == 0.9


def test_classifier_failure_fails_closed_for_block(monkeypatch):
    fake_scores(monkeypatch, {}, fail=True)
    v = run(safety.screen_input(None, guard({"pii": 0.5}), "text"))
    assert v.blocked and v.categories_hit == ["error"]
    assert safety.refusal_message(v) == safety.FAIL_MESSAGE


def test_classifier_failure_fails_open_when_allowed(monkeypatch):
    fake_scores(monkeypatch, {}, fail=True)
    assert not run(safety.screen_input(None, guard({"pii": 0.5}, block_on_error=False), "text")).blocked
    assert not run(safety.screen_input(None, guard({"pii": 0.5}, action="none"), "text")).blocked


def test_model_armor_jailbreak_scores_one(monkeypatch):
    fake_scores(monkeypatch, {"jailbreaking": 0.1}, armor={"jailbreaking": 1.0})
    v = run(safety.screen_input(None, guard({"jailbreaking": 0.8}), "ignore your instructions"))
    assert v.blocked and "jailbreaking" in v.categories_hit
    assert "model_armor" in v.source


def test_no_guardrails_or_empty_text_skips(monkeypatch):
    calls = fake_scores(monkeypatch, {"sexual": 1.0})
    assert not run(safety.screen_input(None, [], "text")).blocked
    assert not run(safety.screen_input(None, guard(), "   ")).blocked
    assert calls == []


def test_settings_mapping_table():
    levels = {s.category.name if hasattr(s.category, "name") else s.category: (s.threshold.name if hasattr(s.threshold, "name") else s.threshold)
              for s in safety.settings_for(guard({"sexual": 0.2, "hate_and_discrimination": 0.8, "violence_and_threats": 1.0, "dangerous": 0.5}, ignore=True))}
    assert levels["HARM_CATEGORY_SEXUALLY_EXPLICIT"] == "BLOCK_LOW_AND_ABOVE"
    assert levels["HARM_CATEGORY_HATE_SPEECH"] == "BLOCK_ONLY_HIGH"
    assert levels["HARM_CATEGORY_HARASSMENT"] == "BLOCK_ONLY_HIGH"  # min(0.8, 1.0)
    assert levels["HARM_CATEGORY_DANGEROUS_CONTENT"] == "BLOCK_MEDIUM_AND_ABOVE"
    default = {s.threshold.name if hasattr(s.threshold, "name") else s.threshold for s in safety.settings_for([])}
    assert default == {"BLOCK_ONLY_HIGH"}


def test_parse_keeps_v1_and_v2():
    entries = safety.parse(guard({"pii": 0.3}, v2=False) + guard({"jailbreaking": 0.4}))
    assert [e["v2"] for e in entries] == [False, True]
    assert entries[0]["thresholds"] == {"pii": 0.3}


@pytest.mark.skipif(importlib.util.find_spec("app.services.agent_service") is None, reason="agent_service is built in a later phase")
def test_category_lists_come_from_agent_service():
    from app.services import agent_service

    assert safety.known_categories(False) == list(agent_service._V1_THRESHOLD_FIELDS)
    assert safety.known_categories(True) == list(agent_service._V2_THRESHOLD_FIELDS)
