"""The Tool Service client rides out a restart instead of failing the workflow step."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from app.services import tool_resolver as tr


def _run(coro):
    return asyncio.run(coro)


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now


@pytest.fixture
def fast_sleep(monkeypatch):
    """Sleeps advance a fake clock instantly."""
    clock = _Clock()
    slept = []

    async def sleep(seconds):
        slept.append(seconds)
        clock.now += seconds

    monkeypatch.setattr(tr.asyncio, "sleep", sleep)
    monkeypatch.setattr(tr.time, "monotonic", clock.monotonic)
    return slept


class _Http:
    """Fake AsyncClient.request: each script item is a Response or an exception to raise."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []

    async def request(self, method, url, **kw):
        self.calls.append((method, url))
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, BaseException):
            raise item
        return item


def _resolver(http, monkeypatch, wait=30):
    monkeypatch.setattr(tr.settings, "TOOL_SERVICE_WAIT_SECONDS", wait, raising=False)
    monkeypatch.setattr(tr.settings, "VAULT_ENABLED", False, raising=False)
    r = tr.ToolResolver("http://tools:8001")
    r.client = http
    return r


def _ok(payload):
    return httpx.Response(200, json=payload)


def test_execute_waits_for_a_restarting_service(fast_sleep, monkeypatch):
    refused = httpx.ConnectError("connection refused")
    http = _Http(refused, refused, _ok({"result": 42}))
    result = _run(_resolver(http, monkeypatch).execute_tool("calc", {"x": 1}))
    assert result == {"result": 42}
    assert len(http.calls) == 3 and fast_sleep == [1.0, 2.0]


def test_an_execution_that_reached_the_service_is_never_resent(fast_sleep, monkeypatch):
    http = _Http(httpx.ReadTimeout("no reply"))
    result = _run(_resolver(http, monkeypatch).execute_tool("calc", {}))
    assert "ReadTimeout" in result["error"]
    assert len(http.calls) == 1 and fast_sleep == []
    # A gateway error on an execution is returned, not retried: it may have run.
    http = _Http(httpx.Response(502, text="bad gateway"), _ok({"result": 1}))
    result = _run(_resolver(http, monkeypatch).execute_tool("calc", {}))
    assert result["error"].startswith("Tool Service returned 502")
    assert len(http.calls) == 1


def test_it_gives_up_after_the_wait_budget(fast_sleep, monkeypatch):
    http = _Http(httpx.ConnectError("refused"))
    result = _run(_resolver(http, monkeypatch, wait=20).execute_tool("calc", {}))
    assert "unreachable" in result["error"] and "waited 20s" in result["error"]
    assert sum(fast_sleep) == pytest.approx(20.0)
    assert max(fast_sleep) <= 10.0


def test_reads_retry_gateway_errors_but_writes_do_not(fast_sleep, monkeypatch):
    http = _Http(httpx.Response(503, text="restarting"), _ok({"id": 7, "name": "calc"}))
    tool = _run(_resolver(http, monkeypatch).get_tool(7))
    assert tool == {"id": 7, "name": "calc"} and len(http.calls) == 2

    http = _Http(httpx.Response(502, text="bad gateway"), _ok({"approved": True}))
    res = _run(_resolver(http, monkeypatch).approve_tool(7))
    assert res["error"].startswith("Tool Service returned 502") and len(http.calls) == 1
