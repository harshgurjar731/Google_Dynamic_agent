"""The Tool Service's LLM client keeps its retry, fallback, hedge and
reasoning-extraction behaviour on Gemini (``app/llm/client.py``).

A fake genai client replaces ``app.llm.google_genai.client``; each model gets a
script of responses or exceptions (``google.genai.errors.APIError``).
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from google.genai import errors as genai_errors

from app.config import settings
from app.llm import client as llm_client
from app.llm import google_genai, speed
from app.llm.routes import FALLBACK, PRIMARY


def api_error(code: int, status: str, message: str = "error") -> genai_errors.APIError:
    return genai_errors.APIError(code, {"error": {"code": code, "status": status, "message": message}})


def response(text: str = "", thought: str = "", tokens: int = 7) -> Any:
    parts = []
    if thought:
        parts.append(SimpleNamespace(text=thought, thought=True))
    if text:
        parts.append(SimpleNamespace(text=text, thought=False))
    return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=parts))],
                           usage_metadata=SimpleNamespace(total_token_count=tokens))


class ScriptedGenai:
    """``models.generate_content`` answers from a per-model script; records calls."""

    def __init__(self, scripts: Dict[str, List[Any]]) -> None:
        self.scripts = {m: list(s) for m, s in scripts.items()}
        self.calls: List[Dict[str, Any]] = []
        self.models = self

    def generate_content(self, model: str, contents: Any, config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        script = self.scripts.get(model) or []
        if not script:
            raise AssertionError(f"no scripted answer left for {model}")
        item = script.pop(0)
        if callable(item) and not isinstance(item, BaseException):
            item = item()
        if isinstance(item, BaseException):
            raise item
        return item

    def models_called(self) -> List[str]:
        return [c["model"] for c in self.calls]


@pytest.fixture
def genai(monkeypatch):
    def install(scripts: Dict[str, List[Any]]) -> ScriptedGenai:
        fake = ScriptedGenai(scripts)
        monkeypatch.setattr(google_genai, "client", lambda: fake)
        return fake

    return install


@pytest.fixture
def sleeps(monkeypatch):
    waited: List[float] = []
    monkeypatch.setattr(llm_client.time, "sleep", lambda s: waited.append(s))
    monkeypatch.setattr(llm_client.random, "uniform", lambda a, b: 0.5)
    return waited


@pytest.fixture
def no_hedge(monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_HEDGE_SECONDS", 0)


MSGS = [{"role": "system", "content": "You write code."}, {"role": "user", "content": "Write add()."}]


# --------------------------------------------------------------------------- retries
def test_429_backs_off_with_jitter_then_succeeds(genai, sleeps, no_hedge, monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_MAX_ATTEMPTS", 3)
    fake = genai({PRIMARY: [api_error(429, "RESOURCE_EXHAUSTED"), api_error(429, "RESOURCE_EXHAUSTED"), response("def add(): ...")]})
    text, model = llm_client.complete("codegen", MSGS)
    assert text == "def add(): ..." and model == PRIMARY
    assert sleeps == [2 ** 1 + 0.5, 2 ** 2 + 0.5]
    assert fake.models_called() == [PRIMARY] * 3


def test_transient_5xx_retried(genai, sleeps, no_hedge, monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_MAX_ATTEMPTS", 2)
    genai({PRIMARY: [api_error(503, "UNAVAILABLE", "try later"), response("ok")]})
    assert llm_client.complete("codegen", MSGS) == ("ok", PRIMARY)
    assert len(sleeps) == 1


def test_client_error_not_retried_goes_to_fallback(genai, sleeps, no_hedge, monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_MAX_ATTEMPTS", 3)
    fake = genai({PRIMARY: [api_error(400, "INVALID_ARGUMENT", "bad request")], FALLBACK: [response("from fallback")]})
    assert llm_client.complete("codegen", MSGS) == ("from fallback", FALLBACK)
    assert sleeps == [] and fake.models_called() == [PRIMARY, FALLBACK]


def test_fallback_after_attempts_exhausted(genai, sleeps, no_hedge, monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_MAX_ATTEMPTS", 2)
    fake = genai({PRIMARY: [api_error(429, "RESOURCE_EXHAUSTED")] * 2, FALLBACK: [response("saved")]})
    assert llm_client.complete("codegen", MSGS) == ("saved", FALLBACK)
    assert fake.models_called() == [PRIMARY, PRIMARY, FALLBACK]


def test_timeout_not_retried_on_same_model(genai, sleeps, no_hedge, monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_MAX_ATTEMPTS", 3)
    fake = genai({PRIMARY: [TimeoutError("timed out")], FALLBACK: [response("ok")]})
    assert llm_client.complete("codegen", MSGS) == ("ok", FALLBACK)
    assert fake.models_called() == [PRIMARY, FALLBACK] and sleeps == []


def test_all_models_fail_raises_unavailable(genai, sleeps, no_hedge):
    genai({PRIMARY: [api_error(500, "INTERNAL")], FALLBACK: [api_error(500, "INTERNAL")]})
    with pytest.raises(llm_client.LLMUnavailable) as info:
        llm_client.complete("codegen", MSGS)
    assert PRIMARY in str(info.value) and FALLBACK in str(info.value)


def test_rejected_effort_dropped_without_counting(genai, sleeps, no_hedge, monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_MAX_ATTEMPTS", 1)
    fake = genai({PRIMARY: [api_error(400, "INVALID_ARGUMENT", "thinking_level is not supported for this model"), response("ok")]})
    assert llm_client.complete("codegen", MSGS) == ("ok", PRIMARY)
    assert fake.calls[0]["config"].thinking_config is not None
    assert fake.calls[1]["config"].thinking_config is None


# --------------------------------------------------------------------------- answer extraction / config
def test_thinking_parts_excluded(genai, no_hedge):
    genai({PRIMARY: [response("final answer", thought="secret reasoning")]})
    text, _ = llm_client.complete("codegen", MSGS)
    assert text == "final answer"


def test_request_config(genai, no_hedge):
    fake = genai({PRIMARY: [response('{"a": 1}')]})
    data, model = llm_client.complete_json("codegen", MSGS)
    assert data == {"a": 1} and model == PRIMARY
    cfg = fake.calls[0]["config"]
    assert cfg.response_mime_type == "application/json"
    assert cfg.http_options.timeout == 1_800_000  # the codegen route default (30 min)
    assert cfg.system_instruction == "You write code."
    assert cfg.thinking_config.thinking_level.value == "HIGH" and cfg.thinking_config.thinking_budget is None
    assert cfg.thinking_config.include_thoughts is False
    contents = fake.calls[0]["contents"]
    assert [c.role for c in contents] == ["user"] and contents[0].parts[0].text == "Write add()."


def test_plain_mode_has_no_json_mime(genai, no_hedge):
    fake = genai({PRIMARY: [response("x")]})
    llm_client.complete("codegen", MSGS)
    assert fake.calls[0]["config"].response_mime_type is None


def test_thinking_mode_by_model_family():
    old = llm_client._thinking("gemini-2.5-flash", "high")
    assert old.thinking_budget == llm_client.BUDGETS["high"] and old.thinking_level is None
    new = llm_client._thinking("gemini-3.8-flash", "none")
    assert new.thinking_level.value == "MINIMAL" and new.thinking_budget is None
    pro = llm_client._thinking("gemini-4-argon", "none")
    assert pro.thinking_level.value == "LOW"  # always-thinking models refuse MINIMAL
    assert llm_client._thinking("gemini-3.8-flash", None) is None


def test_complete_json_recovers_from_fences_and_prose(genai, no_hedge):
    genai({PRIMARY: [response('Here you go:\n```json\n{"ok": true}\n```'), response('Sure! {"n": 2} done')]})
    assert llm_client.complete_json("codegen", MSGS)[0] == {"ok": True}
    assert llm_client.complete_json("codegen", MSGS)[0] == {"n": 2}


def test_complete_json_invalid_raises(genai, no_hedge):
    genai({PRIMARY: [response("not json at all")]})
    with pytest.raises(ValueError):
        llm_client.complete_json("codegen", MSGS)


def test_strip_fences_and_extract_text():
    assert llm_client.strip_fences("```python\nprint(1)\n```") == "print(1)"
    assert llm_client.strip_fences("plain") == "plain"
    assert llm_client.extract_text([{"type": "thinking", "text": "x"}, {"type": "text", "text": "y"}]) == "y"


# --------------------------------------------------------------------------- hedge and breaker
def test_hedge_starts_fallback_when_primary_is_slow(genai, monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_HEDGE_SECONDS", 0.05)
    speed.record(PRIMARY, 100.0)
    speed.record(FALLBACK, 1.0)
    release = threading.Event()

    def slow():
        release.wait(5)
        return response("late")

    fake = genai({PRIMARY: [slow], FALLBACK: [response("fast")]})
    t0 = time.monotonic()
    try:
        text, model = llm_client.complete("codegen", MSGS)
    finally:
        release.set()
    assert (text, model) == ("fast", FALLBACK)
    assert time.monotonic() - t0 < 2.0
    assert set(fake.models_called()) == {PRIMARY, FALLBACK}


def test_no_hedge_when_primary_answers_in_time(genai, monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_HEDGE_SECONDS", 2)
    speed.record(PRIMARY, 100.0)
    speed.record(FALLBACK, 1.0)
    fake = genai({PRIMARY: [response("quick")], FALLBACK: [response("unused")]})
    assert llm_client.complete("codegen", MSGS) == ("quick", PRIMARY)
    assert fake.models_called() == [PRIMARY]


def test_breaker_moves_slow_model_back(genai, no_hedge):
    speed.strike(PRIMARY, 300.0, "timed out")
    speed.strike(PRIMARY, 300.0, "timed out")
    assert speed.skipped(PRIMARY)
    fake = genai({FALLBACK: [response("first now")]})
    assert llm_client.complete("codegen", MSGS) == ("first now", FALLBACK)
    assert fake.models_called() == [FALLBACK]
