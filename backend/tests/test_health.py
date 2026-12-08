"""System status for users and system health for admins (app.health). No network calls."""
from __future__ import annotations

import asyncio

import pytest

from app import health
from app.auth import workers
from app.health import Check


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _fresh():
    health.clear_cache()
    health._lock = None
    yield
    health.clear_cache()


@pytest.fixture
def services(monkeypatch):
    """Every dependency healthy; a test replaces the entries it cares about."""
    state = {
        "database": Check("database", "Database", "ok", "critical", "The database is answering."),
        "ai_provider": Check("ai_provider", "AI models (Google)", "ok", "critical", "Gemini is answering."),
        "tool_service": Check("tool_service", "Tool Service", "ok", "major", "The Tool Service is answering."),
        "worker": None,
        "knowledge_graph": Check("knowledge_graph", "Knowledge graph", "ok", "minor", "The knowledge graph is answering."),
        "observability": Check("observability", "Observability", "ok", "minor", "Traces go to Cloud Trace."),
        "vault": Check("vault", "Vault", "ok", "major", "The vault is unlocked."),
        "model_catalog": Check("model_catalog", "Model catalog", "ok", "minor", "The catalog is fresh."),
        "temporal": None,
        "workspace_checks": [Check("workers", "Workflow workers", "ok", "major", "Every workspace's worker is running.")],
    }

    async def ai_provider(ctx, label="", cache_key=None):
        return state["ai_provider"]

    async def tool_service():
        return state["tool_service"]

    async def worker(ws):
        return state["worker"]

    async def temporal():
        return state["temporal"]

    monkeypatch.setattr(health, "_provider_context", lambda ws: (None, None))
    monkeypatch.setattr(health, "_database", lambda: state["database"])
    monkeypatch.setattr(health, "_ai_provider", ai_provider)
    monkeypatch.setattr(health, "_tool_service", tool_service)
    monkeypatch.setattr(health, "_worker", worker)
    monkeypatch.setattr(health, "_temporal", temporal)
    monkeypatch.setattr(health, "_knowledge_graph", lambda: state["knowledge_graph"])
    monkeypatch.setattr(health, "_observability", lambda: state["observability"])
    monkeypatch.setattr(health, "_vault", lambda: state["vault"])
    monkeypatch.setattr(health, "_model_catalog", lambda: state["model_catalog"])
    monkeypatch.setattr(health, "_workspace_rows",
                        lambda: ([{"id": "ws1", "name": "Acme", "worker_state": "running"}], state["workspace_checks"]))
    return state


def test_all_good_reads_as_operational(services):
    s = _run(health.user_status("ws1"))
    assert s["status"] == "operational" and s["headline"] == "All systems operational"
    assert s["issues"] == []
    assert {c["key"] for c in s["components"]} == {"database", "ai_provider", "tool_service", "knowledge_graph"}


def test_users_see_issues_in_plain_language(services):
    services["tool_service"] = Check("tool_service", "Tool Service", "down", "major",
                                     "The tools service is not answering.", impact="Activities cannot run.",
                                     details={"url": "http://tool-service:8001", "error": "ConnectError"})
    s = _run(health.user_status("ws1"))
    assert s["status"] == "degraded" and s["headline"] == "Some features are affected"
    issue = s["issues"][0]
    assert issue == {"key": "tool_service", "name": "Tools", "state": "down",
                     "message": "The tools service is not answering.", "impact": "Activities cannot run."}
    assert "details" not in issue and "latency_ms" not in issue


def test_ai_provider_down_is_an_outage(services):
    services["ai_provider"] = Check("ai_provider", "AI models (Google)", "down", "critical",
                                    "Gemini did not answer.", impact="Agents cannot answer.")
    s = _run(health.user_status("ws1"))
    assert s["status"] == "outage" and s["headline"] == "The platform is unavailable"


def test_an_optional_graph_down_is_a_notice_not_degradation(services):
    services["knowledge_graph"] = Check("knowledge_graph", "Knowledge graph", "off", "minor",
                                        "The knowledge graph is not connected.", impact="Graph search is unavailable.")
    s = _run(health.user_status("ws1"))
    assert s["status"] == "operational"
    assert [i["key"] for i in s["issues"]] == ["knowledge_graph"]


def test_the_temporal_check_sits_inside_the_worker_component(monkeypatch):
    monkeypatch.setattr(workers, "_enabled", lambda: True)
    monkeypatch.setattr(workers, "worker_for", lambda ws: {"published_workflows": ["claims"], "state": "running",
                                                          "deployment": "ws1", "restarts": 0})

    async def temporal_down():
        return "connection refused"

    monkeypatch.setattr(health, "_temporal", temporal_down)
    check = _run(health._worker("ws1"))
    assert check.key == "worker" and check.state == "down" and check.severity == "major"
    assert "workflow engine is not answering" in check.message
    assert check.details["published"] == 1

    async def temporal_up():
        return None

    monkeypatch.setattr(health, "_temporal", temporal_up)
    assert _run(health._worker("ws1")).state == "ok"
    # Nothing published: no worker component at all.
    monkeypatch.setattr(workers, "worker_for", lambda ws: {"published_workflows": []})
    assert _run(health._worker("ws1")) is None


def test_admin_health_has_details_and_the_per_workspace_workers(services):
    services["temporal"] = "deadline exceeded"
    h = _run(health.admin_health(refresh=True))
    keys = [c["key"] for c in h["components"]]
    assert keys[0] == "api" and "temporal" in keys and "workers" in keys and "vault" in keys
    api = h["components"][0]
    assert api["details"]["version"] == health.VERSION and "uptime_seconds" in api["details"]
    temporal = next(c for c in h["components"] if c["key"] == "temporal")
    assert temporal["state"] == "down" and "deadline exceeded" in temporal["message"]
    assert h["status"] == "degraded"
    assert h["workspaces"] == [{"id": "ws1", "name": "Acme", "worker_state": "running"}]


def test_a_failing_check_is_reported_not_raised(services, monkeypatch):
    async def boom():
        raise RuntimeError("socket closed")

    monkeypatch.setattr(health, "_tool_service", boom)
    s = _run(health.user_status("ws2"))
    tool = next(c for c in s["components"] if c["key"] == "tool_service")
    assert tool["state"] == "down" and "socket closed" in tool["message"]


def test_the_verdict_rules_hold():
    def c(sev, state):
        return Check("k", "K", state, sev, "")

    assert health._verdict([c("critical", "ok"), c("minor", "down")]) == "operational"
    assert health._verdict([c("major", "degraded")]) == "degraded"
    assert health._verdict([c("major", "down"), c("critical", "degraded")]) == "degraded"
    assert health._verdict([c("critical", "down")]) == "outage"
    assert health._verdict([c("major", "off")]) == "operational"
