"""A slow model cannot stall a build. Six small activities once took 70 minutes, because each call waited out a
5-minute timeout, up to three times, on the same model. Calls are simulated with short delays, so these tests are
timing-based."""
from __future__ import annotations

import threading
import time

import pytest

from app.config import settings
from app.llm import client as llm_client
from app.llm import routes, speed

_sleep = time.sleep  # the simulated calls keep real delays when a test patches time.sleep


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    speed.reset()
    monkeypatch.setattr(settings, "TOOL_MODEL_MAX_ATTEMPTS", 3)
    yield
    speed.reset()


def _models(monkeypatch, behaviour):
    """``behaviour[model]`` is (delay seconds, answer or exception)."""
    calls, lock = [], threading.Lock()

    def call(route, model, messages, json_mode, effort):
        with lock:
            calls.append(model)
        delay, outcome = behaviour[model]
        _sleep(delay)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome, 3

    monkeypatch.setattr(llm_client, "_call", call)
    return calls


def test_a_slow_model_is_raced_against_the_fallback(monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_HEDGE_SECONDS", 0.2)
    speed.record(routes.PRIMARY, 30.0)  # known to be slow
    speed.record(routes.FALLBACK, 2.0)
    calls = _models(monkeypatch, {routes.PRIMARY: (1.5, "slow answer"), routes.FALLBACK: (0.05, "fast answer")})
    t0 = time.monotonic()
    text, model = llm_client.complete("codegen", [{"role": "user", "content": "x"}])
    assert (text, model) == ("fast answer", routes.FALLBACK) and time.monotonic() - t0 < 1.2
    assert calls == [routes.PRIMARY, routes.FALLBACK]
    assert speed._stats[routes.PRIMARY]["strikes"] == 1  # it lost the hedge


def test_a_model_that_keeps_losing_is_skipped(monkeypatch):
    for _ in range(speed.STRIKES):
        speed.strike(routes.PRIMARY, 300.0, "timed out")
    assert speed.skipped(routes.PRIMARY) and speed.expected(routes.PRIMARY) >= 12.0
    assert llm_client._order(routes.route_for("codegen")) == [routes.FALLBACK, routes.PRIMARY]
    calls = _models(monkeypatch, {routes.PRIMARY: (0, "primary"), routes.FALLBACK: (0, "fallback")})
    monkeypatch.setattr(settings, "TOOL_MODEL_HEDGE_SECONDS", 0)
    assert llm_client.complete("repair", [])[1] == routes.FALLBACK and calls == [routes.FALLBACK]
    speed.record(routes.PRIMARY, 5.0)  # a success resets the strikes, not the open breaker
    assert speed._stats[routes.PRIMARY]["strikes"] == 0


def test_a_timeout_is_not_retried_on_the_same_model(monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_HEDGE_SECONDS", 0)
    sleeps = []
    monkeypatch.setattr(llm_client.time, "sleep", sleeps.append)
    calls = _models(monkeypatch, {routes.PRIMARY: (0, TimeoutError("Read timed out")),
                                  routes.FALLBACK: (0, "fallback answer")})
    assert llm_client.complete("codegen", []) == ("fallback answer", routes.FALLBACK)
    assert calls == [routes.PRIMARY, routes.FALLBACK] and sleeps == []
    assert speed._stats[routes.PRIMARY]["strikes"] == 1


def test_a_rate_limit_is_retried_with_backoff_before_the_fallback(monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_HEDGE_SECONDS", 0)
    sleeps = []
    monkeypatch.setattr(llm_client.time, "sleep", sleeps.append)
    calls = _models(monkeypatch, {routes.PRIMARY: (0, RuntimeError("429 RESOURCE_EXHAUSTED")),
                                  routes.FALLBACK: (0, "ok")})
    assert llm_client.complete("codegen", [])[1] == routes.FALLBACK
    assert calls == [routes.PRIMARY] * 3 + [routes.FALLBACK]
    assert len(sleeps) == 2 and 2 <= sleeps[0] < 3 and 4 <= sleeps[1] < 5  # 2^n + jitter


def test_a_fast_primary_is_not_hedged_and_the_fallback_is_another_model(monkeypatch):
    monkeypatch.setattr(settings, "TOOL_MODEL_HEDGE_SECONDS", 0.05)
    speed.record(routes.PRIMARY, 2.0)
    speed.record(routes.FALLBACK, 9.0)
    calls = _models(monkeypatch, {routes.PRIMARY: (0.2, "primary"), routes.FALLBACK: (0, "fallback")})
    assert llm_client.complete("codegen", []) == ("primary", routes.PRIMARY)
    assert calls == [routes.PRIMARY]  # waited on: the fallback is not expected to be faster
    assert routes.other_model(routes.PRIMARY, routes.PRIMARY) == routes.FALLBACK
    assert routes.other_model(routes.FALLBACK, None) == routes.PRIMARY
    assert routes.other_model(routes.PRIMARY, routes.LIGHT) == routes.LIGHT
