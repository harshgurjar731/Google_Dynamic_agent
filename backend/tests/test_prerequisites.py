"""Run prerequisites: what blocks a run, what only warns, and how to fix each (workflow_engine.prerequisites)."""
from __future__ import annotations

import asyncio

import pytest

from app.services.workflow_engine import prerequisites as prereq
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep


def run(coro):
    return asyncio.run(coro)


class NotFound(Exception):
    status = 404


class FakeAgents:
    def __init__(self, agents):
        self.agents = agents

    async def get_async(self, agent_id):
        if agent_id not in self.agents:
            raise NotFound(f"agent {agent_id} not found")
        return self.agents[agent_id]


class FakeClient:
    def __init__(self, agents=None):
        self.agents = FakeAgents(agents if agents is not None else {
            "a1": {"id": "a1", "name": "Assessor", "tools": []}})


@pytest.fixture
def services(monkeypatch):
    """The tool service, connectors, vault, attachments and libraries, all scripted."""
    from app.services import bundled_tools, connector_service, library_service
    from app.services.tool_resolver import tool_resolver
    from app.vault import store as vault_store

    state = {
        "up": True,
        "versions": {"score_loan": [{"id": "t1", "version": 2, "status": "approved", "is_active": True}]},
        "vault": {},
        "env": {},
        "connectors": {"crm": {"id": "crm", "name": "CRM", "is_authenticated": True, "auth_type": "oauth2",
                               "active": True}},
        "libraries": [{"id": "lib1", "name": "Policies", "document_count": 4}],
    }

    async def health_check():
        return state["up"]

    async def get_tool_versions(name):
        return state["versions"].get(name, [])

    async def secrets_status(names):
        return {"secrets": state["env"]}

    async def get_connector(cid):
        if cid not in state["connectors"]:
            raise LookupError(f"Connector {cid} not found")
        return state["connectors"][cid]

    async def list_libraries():
        return state["libraries"]

    monkeypatch.setattr(tool_resolver, "health_check", health_check)
    monkeypatch.setattr(tool_resolver, "get_tool_versions", get_tool_versions)
    monkeypatch.setattr(tool_resolver, "secrets_status", secrets_status)
    monkeypatch.setattr(bundled_tools, "enabled", lambda: False)
    monkeypatch.setattr(connector_service, "get_connector", get_connector)
    monkeypatch.setattr(library_service, "list_libraries", list_libraries)
    monkeypatch.setattr(vault_store, "status", lambda names, consumer=None: {
        n: state["vault"].get(n, {"usable": False, "reason": "missing"}) for n in names})
    return state


def _definition(*extra, deployed=True, secrets=None):
    steps = [
        {"id": "assess", "type": "agent", "config": {"agent_id": "a1", "query_template": "Assess {{x}}"},
         "next_steps": ["score"]},
        {"id": "score", "type": "tool", "config": {"tool_name": "score_loan", "arguments": {},
                                                   **({"code_requirement": {"secrets": secrets}} if secrets else {})},
         "next_steps": [s["id"] for s in extra[:1]]},
        *extra,
    ]
    return WorkflowDefinition(name="loan_flow", entry_step="assess", is_deployed=deployed,
                              input_schema=[{"name": "x", "type": "string", "required": True}],
                              steps=[WorkflowStep(**s) for s in steps])


def _check(definition, client=None):
    return run(prereq.check_prerequisites(definition, client or FakeClient()))


def _item(result, key):
    return next(i for i in result["items"] if i["id"] == key)


# --------------------------------------------------------------------------- ready
def test_with_everything_in_place_the_workflow_is_ready(services):
    result = _check(_definition())
    assert result["ready"] is True and result["blocking_count"] == 0 and result["warning_count"] == 0
    statuses = {i["id"]: i["status"] for i in result["items"]}
    assert statuses["validation"] == "met" and statuses["tool_service"] == "met"
    assert statuses["activity.score"] == "met" and statuses["agent.assess"] == "met"
    assert _item(result, "inputs.required")["detail"] == "A run needs: x."
    assert _item(result, "activity.score")["action"]["to"] == "/workflows/activities/t1"


# --------------------------------------------------------------------------- blocks
def test_a_missing_activity_blocks_with_a_build_action(services):
    services["versions"] = {}
    result = _check(_definition())
    item = _item(result, "activity.score")
    assert result["ready"] is False and item["blocking"] is True
    assert item["title"] == "Activity score_loan is missing"
    assert item["action"] == {"type": "rebuild", "step_id": "score", "label": "Build it now"}


def test_a_pending_activity_needs_approval(services):
    services["versions"] = {"score_loan": [{"id": "t9", "version": 1, "status": "pending",
                                            "spec": {"side_effects": "write"}}]}
    item = _item(_check(_definition()), "activity.score")
    assert item["status"] == "unmet" and item["title"] == "Activity score_loan needs approval"
    assert "declares side effects" in item["detail"]
    assert item["action"]["type"] == "approve" and item["action"]["tool_id"] == "t9"


def test_a_missing_secret_blocks_with_configuration_steps(services):
    result = _check(_definition(secrets=["BUREAU_KEY"]))
    item = _item(result, "secret.score.BUREAU_KEY")
    assert item["blocking"] and item["title"] == "Secret BUREAU_KEY is missing"
    assert any("Settings → Vault" in step for step in item["instructions"])
    assert item["action"]["to"] == "/settings?category=vault&create=BUREAU_KEY"

    services["vault"] = {"BUREAU_KEY": {"usable": False, "reason": "expired", "id": "v1"}}
    item = _item(_check(_definition(secrets=["BUREAU_KEY"])), "secret.score.BUREAU_KEY")
    assert "has expired" in item["detail"] and item["action"]["to"] == "/settings?category=vault&secret=v1"

    services["vault"] = {}
    services["env"] = {"BUREAU_KEY": {"allowed": True, "set": True}}
    item = _item(_check(_definition(secrets=["BUREAU_KEY"])), "secret.score.BUREAU_KEY")
    assert item["status"] == "met" and "vault fallback" in item["detail"]


def test_the_tool_service_being_down_blocks_and_skips_the_activity_checks(services):
    services["up"] = False
    result = _check(_definition(secrets=["BUREAU_KEY"]))
    assert _item(result, "tool_service")["blocking"] is True
    ids = [i["id"] for i in result["items"]]
    assert "activity.score" not in ids and "secret.score.BUREAU_KEY" not in ids


def test_a_deleted_agent_blocks(services):
    result = _check(_definition(), FakeClient(agents={}))
    item = _item(result, "agent.assess")
    assert item["blocking"] and item["detail"] == "Agent a1 no longer exists."


def test_an_unconnected_connector_step_blocks_with_a_connect_link(services):
    services["connectors"]["crm"]["is_authenticated"] = False
    post = {"id": "post", "type": "connector", "config": {"connector_id": "crm", "tool_name": "update_record"}}
    item = _item(_check(_definition(post)), "connector.post")
    assert item["blocking"] and item["title"] == "Connector CRM is not connected"
    assert item["action"] == {"type": "link", "to": "/connectors?connector=crm", "label": "Connect"}


def test_validation_errors_block_with_a_builder_link(services):
    definition = _definition()
    definition.steps[1].config["tool_name"] = ""
    result = _check(definition)
    errors = [i for i in result["items"] if i["category"] == "validation"]
    assert errors and all(i["blocking"] for i in errors)
    assert errors[0]["action"]["to"] == "/workflows/loan_flow/edit"


# --------------------------------------------------------------------------- warnings only
def test_an_agent_connector_and_an_empty_library_only_warn(services):
    services["connectors"]["crm"]["is_authenticated"] = False
    services["libraries"] = [{"id": "lib1", "name": "Policies", "document_count": 0}]
    agents = {"a1": {"id": "a1", "name": "Assessor", "tools": [
        {"type": "connector", "connector_id": "crm"}, {"type": "document_library", "library_ids": ["lib1", "gone"]}]}}
    result = _check(_definition(), FakeClient(agents))
    assert result["ready"] is True
    warn = {i["id"]: i for i in result["items"] if i["status"] == "warning"}
    assert set(warn) == {"agent.assess.connector.crm", "agent.assess.library.lib1", "agent.assess.library.gone"}
    assert warn["agent.assess.library.lib1"]["title"] == "Assessor: library Policies is empty"


def test_an_unregistered_workflow_only_warns(services):
    result = _check(_definition(deployed=False))
    assert result["ready"] is True and result["warning_count"] == 1
    assert _item(result, "deployment")["status"] == "warning"


def test_a_failing_check_is_a_warning_not_a_crash(services, monkeypatch):
    async def broken(step, client, libraries):
        raise RuntimeError("agents API exploded")

    monkeypatch.setattr(prereq, "_agent_items", broken)
    result = _check(_definition())
    assert any(i["category"] == "check" and "exploded" in i["detail"] for i in result["items"])
    assert result["ready"] is True


# --------------------------------------------------------------------------- the route
def test_the_route_refuses_a_run_while_prerequisites_are_unmet(services, monkeypatch):
    from fastapi.testclient import TestClient

    from app.dependencies import get_ai_client
    from app.main import app
    from app.routes import workflows as routes
    from app.services.workflow_engine import engine

    services["versions"] = {}
    monkeypatch.setattr(engine, "get_workflow", lambda name: _definition() if name == "loan_flow" else None)

    async def must_not_start(*a, **k):
        raise AssertionError("a run started although a prerequisite is unmet")

    monkeypatch.setattr(routes, "start_workflow_execution", must_not_start)
    app.dependency_overrides[get_ai_client] = lambda: FakeClient()
    try:
        resp = TestClient(app).post("/api/workflows/loan_flow/execute", json={"input": {"x": "1"}})
    finally:
        app.dependency_overrides.pop(get_ai_client, None)
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["message"] == "This workflow is not ready to run."
    assert detail["prerequisites"]["ready"] is False
    assert any(i["id"] == "activity.score" and i["blocking"] for i in detail["prerequisites"]["items"])
