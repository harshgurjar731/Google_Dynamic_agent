"""Delete rules (services/delete_rules): refusals, detaching and graph clean-up. No Google Cloud or Tool Service calls."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import app.rag
from app.dependencies import get_ai_client  # the real dependency: overrides are keyed on it
from app.services import agent_service, delete_rules, library_service, tool_registry
from app.services.workflow_engine import engine
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep


def run(coro):
    return asyncio.run(coro)


def _fn(name):
    return {"type": "function", "function": {"name": name}}


AGENTS = [
    {"id": "a1", "name": "Underwriter", "tools": [_fn("score_risk"), _fn("lookup_company"),
                                                   {"type": "document_library", "library_ids": ["lib-policy"]}]},
    {"id": "a2", "name": "Clerk", "tools": [_fn("lookup_company")]},
    {"id": "a3", "name": "Writer", "tools": []},
]


def _wf(name, tool, archived=False):
    return WorkflowDefinition(name=name, archived=archived, steps=[
        WorkflowStep(id="first", type="agent", config={"agent_id": "a1"}),
        WorkflowStep(id="calc", type="tool", config={"tool_name": tool}),
    ])


# --------------------------------------------------------------------------- fixtures
class _FakeAgentsApi:
    def __init__(self, agents):
        self.agents = agents

    def list(self, page=0, page_size=100):
        return self.agents[page * page_size:(page + 1) * page_size]


@pytest.fixture
def agents():
    return SimpleNamespace(agents=_FakeAgentsApi([dict(a) for a in AGENTS]))


@pytest.fixture
def workflows(monkeypatch):
    items = [_wf("loans", "affordability_calculation"), _wf("old_loans", "legacy_score", archived=True)]
    monkeypatch.setattr(engine, "list_workflows", lambda: items)
    return items


@pytest.fixture
def graph(monkeypatch):
    calls = {"annotations": [], "documents": [], "cypher": []}
    from app.catalog import store as catalog_store

    def delete_subject_annotations(subject_type, subject_id):
        calls["annotations"].append((subject_type, subject_id))
        return 2

    monkeypatch.setattr(catalog_store, "delete_subject_annotations", delete_subject_annotations)
    fake = SimpleNamespace(
        delete_document_graph=lambda doc_id, library_id: calls["documents"].append((library_id, doc_id)) or {"nodes": 3},
        _run=lambda query, **kw: calls["cypher"].append((query, kw)))
    monkeypatch.setattr(app.rag, "graph_store", fake, raising=False)
    return calls


@pytest.fixture
def services(monkeypatch, agents):
    calls = {"updated": [], "deleted_agents": [], "deleted_libraries": [], "deleted_documents": []}

    async def update_agent(client, agent_id, data, skip_rules=False):
        calls["updated"].append((agent_id, data, skip_rules))
        return {"id": agent_id}

    async def delete_agent(client, agent_id):
        calls["deleted_agents"].append(agent_id)
        return {"deleted": True, "id": agent_id}

    async def delete_library(library_id):
        calls["deleted_libraries"].append(library_id)
        return {"deleted": True, "library_id": library_id}

    async def delete_document(library_id, document_id):
        calls["deleted_documents"].append((library_id, document_id))
        return {"deleted": True, "library_id": library_id, "document_id": document_id}

    async def refresh():
        return None

    monkeypatch.setattr(agent_service, "update_agent", update_agent)
    monkeypatch.setattr(agent_service, "delete_agent", delete_agent)
    monkeypatch.setattr(library_service, "delete_library", delete_library)
    monkeypatch.setattr(library_service, "delete_document", delete_document)
    monkeypatch.setattr(tool_registry, "refresh_dynamic_tools", refresh)
    monkeypatch.setattr("app.dependencies.get_ai_client", lambda: agents)
    return calls


@pytest.fixture
def tool_service(monkeypatch):
    from app.services.tool_resolver import tool_resolver

    records = {
        1: {"id": 1, "name": "affordability_calculation", "purpose": "activity", "status": "approved"},
        2: {"id": 2, "name": "lookup_company", "purpose": "tool", "status": "approved"},
        3: {"id": 3, "name": "draft_tool", "purpose": "tool", "status": "pending"},
    }
    deleted = []

    async def get_tool(tool_id):
        return records.get(tool_id) or {"error": "not found"}

    async def delete_tool(tool_id):
        deleted.append(tool_id)
        return {"ok": True}

    monkeypatch.setattr(tool_resolver, "get_tool", get_tool)
    monkeypatch.setattr(tool_resolver, "delete_tool", delete_tool)
    return deleted


@pytest.fixture
def client(services, agents):
    from fastapi.testclient import TestClient

    from app.main import app

    app.dependency_overrides[get_ai_client] = lambda: agents
    try:
        yield TestClient(app)  # no lifespan
    finally:
        app.dependency_overrides.pop(get_ai_client, None)


# --------------------------------------------------------------------------- rules
def test_workflow_usage_includes_archived_workflows(workflows):
    users = delete_rules.workflows_using_tool("legacy_score")
    assert users == [{"name": "old_loans", "archived": True, "steps": ["calc"]}]
    assert delete_rules.workflows_using_tool("unused") == []


def test_an_activity_in_use_is_refused(workflows):
    with pytest.raises(delete_rules.InUse) as err:
        delete_rules.check_tool_deletable("affordability_calculation", "activity")
    assert "The activity 'affordability_calculation' is used by 1 workflow(s): loans" in err.value.message
    assert err.value.users[0]["name"] == "loans"
    delete_rules.check_tool_deletable("unused")  # no error


def test_a_library_attached_to_an_agent_is_refused(agents):
    with pytest.raises(delete_rules.InUse) as err:
        delete_rules.check_library_deletable("lib-policy", "Policy", client=agents)
    assert "attached to 1 agent(s): Underwriter" in err.value.message
    assert err.value.users == [{"id": "a1", "name": "Underwriter"}]
    delete_rules.check_library_deletable("lib-other", client=agents)


def test_detaching_keeps_the_agents_other_attachments(agents, services):
    detached = run(delete_rules.detach_tool_from_agents(agents, "lookup_company"))
    assert detached == ["a1", "a2"]
    by_id = {agent_id: (data, skip) for agent_id, data, skip in services["updated"]}
    assert by_id["a1"][0]["tools"] == ["score_risk", "document_library"]
    assert by_id["a1"][0]["document_library_ids"] == ["lib-policy"]
    assert by_id["a2"][0]["tools"] == []
    assert all(skip for _, skip in by_id.values())


def test_a_failed_detach_names_the_agent(agents, monkeypatch):
    async def failing(client, agent_id, data, skip_rules=False):
        raise ValueError("boom")

    monkeypatch.setattr(agent_service, "update_agent", failing)
    with pytest.raises(RuntimeError, match="from agent 'Underwriter': boom"):
        run(delete_rules.detach_tool_from_agents(agents, "score_risk"))


def test_names_are_listed_readably():
    assert delete_rules._names(["a"]) == "a"
    assert delete_rules._names(["a", "b", "c"]) == "a, b and c"
    assert delete_rules._names([str(i) for i in range(8)]) == "0, 1, 2, 3, 4, 5 and 2 more"


# --------------------------------------------------------------------------- through the API
def test_an_activity_used_by_a_workflow_is_not_deleted(client, workflows, tool_service, graph):
    resp = client.delete("/api/tools/1")
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert "used by 1 workflow(s): loans" in detail["message"]
    assert tool_service == [] and graph["annotations"] == []


def test_a_tool_is_detached_from_its_agents_then_deleted(client, services, workflows, tool_service, graph):
    resp = client.delete("/api/tools/2")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["deleted"] == 2 and body["name"] == "lookup_company"
    assert body["detached_from"] == ["a1", "a2"]
    assert tool_service == [2]
    assert graph["annotations"] == [("tool", "lookup_company")]


def test_a_pending_version_is_deleted_without_checks(client, services, tool_service, graph, monkeypatch):
    monkeypatch.setattr(engine, "list_workflows", lambda: pytest.fail("no usage check for a pending version"))
    resp = client.delete("/api/tools/3")
    assert resp.status_code == 200
    assert resp.json()["detached_from"] == [] and tool_service == [3]
    assert services["updated"] == []


def test_native_tools_cannot_be_deleted(client):
    assert client.delete("/api/tools/native-calculator").status_code == 400


def test_a_library_attached_to_an_agent_cannot_be_deleted(client, services, graph):
    resp = client.delete("/api/libraries/lib-policy")
    assert resp.status_code == 409
    assert resp.json()["users"] == [{"id": "a1", "name": "Underwriter"}]
    assert services["deleted_libraries"] == []


def test_an_unattached_library_is_deleted_and_leaves_the_graph(client, services, graph):
    resp = client.delete("/api/libraries/lib-free")
    assert resp.status_code == 200, resp.text
    assert resp.json()["graph"] == {"annotations_removed": 2}
    assert services["deleted_libraries"] == ["lib-free"]
    assert graph["annotations"] == [("library", "lib-free")]


def test_deleting_an_agent_removes_only_the_agent(client, services, workflows, graph, tool_service):
    resp = client.delete("/api/agents/a1")
    assert resp.status_code == 200, resp.text
    assert services["deleted_agents"] == ["a1"]
    assert graph["annotations"] == [("agent", "a1")]
    assert tool_service == [] and services["deleted_libraries"] == [] and services["updated"] == []


def test_deleting_a_library_document_removes_its_graph_slice(client, services, graph):
    resp = client.delete("/api/libraries/lib-policy/documents/doc-7")
    assert resp.status_code == 200, resp.text
    assert services["deleted_documents"] == [("lib-policy", "doc-7")]
    assert graph["documents"] == [("lib-policy", "doc-7")]
    assert resp.json()["graph"]["graph"] == {"nodes": 3}


def test_forgetting_concepts():
    assert delete_rules.forget_concepts_in_neo4j([]) == {"deleted": 0}


def test_forgetting_concepts_runs_one_query(graph):
    assert delete_rules.forget_concepts_in_neo4j(["c1", "", "c2"]) == {"deleted": 2}
    assert graph["cypher"][0][1] == {"ids": ["c1", "c2"]}
