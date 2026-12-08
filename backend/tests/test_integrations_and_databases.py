"""Integrations and databases in planning and export: the prerequisite question asks how each external application
is reached (connector / MCP server, or code) and which database connection each database is; the plan follows the
answer; a database step is one tested SQL statement; and the export carries all of it. The model and the connector
service are stubbed; the platform database and the user's database are temporary SQLite files."""
from __future__ import annotations

import asyncio
import io
import json
import os
import sqlite3
import tempfile
import zipfile

import pytest

import app.db_connections.models  # noqa: F401 - registers the tables before the vault fixture creates them
from app.build_prereqs import analysis, apply, ask, resolve
from app.build_prereqs.layer import BuildPrerequisitesLayer
from app.build_prereqs.models import METADATA_KEY
from app.config import settings
from app.core import decision
from app.core.context import PipelineContext
from app.core.specs import AgentSpec, CapabilitySpec, WorkflowSpec
from app.db_connections import engines, portable, queries, store, tools
from app.layers.workflow import data_contract_layer
from app.layers.workflow.database_layer import BINDINGS_KEY, DatabaseQueryLayer
from app.services import connector_service
from app.services.workflow_engine import dry_run

from tests.test_build_prereqs import FakeRun, vault  # noqa: F401 - the vault fixture


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def dbs(vault, monkeypatch):  # noqa: F811
    """The platform database (vault fixture) seen by the connection and query stores, and a claims database file."""
    from app import database

    monkeypatch.setattr(store, "SessionLocal", database.SessionLocal)
    monkeypatch.setattr(queries, "SessionLocal", database.SessionLocal)
    monkeypatch.setattr(settings, "PREREQ_ASK_INTEGRATIONS", True, raising=False)
    path = os.path.join(tempfile.mkdtemp(prefix="claims_"), "claims.db").replace("\\", "/")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE claims (id INTEGER PRIMARY KEY, policy_id TEXT NOT NULL, amount NUMERIC, status TEXT)")
    con.executemany("INSERT INTO claims VALUES (?, ?, ?, ?)",
                    [(1, "P1", 120.5, "open"), (2, "P1", 80, "closed"), (3, "P2", 10, "open")])
    con.commit()
    con.close()
    return path


def _connect(path, **extra):
    form = {"name": "claims db", "label": "Claims database", "engine": "sqlite", "database": path}
    form.update(extra)
    return store.create(form)


def _rows(path, sql):
    con = sqlite3.connect(path)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


# --------------------------------------------------------------------------- engines and connections
def test_statements_are_classified_conservatively():
    assert engines.classify("SELECT * FROM claims") == "read"
    assert engines.classify("  -- note\nWITH x AS (SELECT 1) SELECT * FROM x") == "read"
    assert engines.classify("UPDATE claims SET status = 'x'") == "write"
    assert engines.classify("INSERT INTO claims (id) VALUES (9)") == "write"
    assert engines.classify("DROP TABLE claims") == "destructive"
    assert engines.classify("SELECT 1; DELETE FROM claims") == "multiple"
    assert engines.classify("") == "multiple"
    assert engines.bound_parameters("SELECT * FROM t WHERE a = :a AND b = :b AND c = :a AND d = '10:30'") == ["a", "b"]


def test_url_composition_escapes_credentials_and_round_trips():
    url = engines.compose_url("postgresql", "db.example.com", None, "claims", "ann@corp", "p@ss:w/rd", "require")
    assert "p%40ss%3Aw%2Frd" in url and "ann%40corp:" in url and "sslmode=require" in url
    parts = engines.parse_url(url)
    assert parts["engine"] == "postgresql" and parts["host"] == "db.example.com" and parts["port"] == 5432
    assert parts["username"] == "ann@corp" and parts["password"] == "p@ss:w/rd" and parts["ssl_mode"] == "require"
    assert "secret" not in engines.redact("postgresql://ann:secret@h/db")
    assert engines.compose_url("sqlite", database="/data/c.db") == "sqlite:////data/c.db"


def test_a_connection_keeps_its_url_only_in_the_vault(dbs, vault):  # noqa: F811
    conn = _connect(dbs)
    assert conn["name"] == "CLAIMS_DB" and conn["secret_name"] == "CLAIMS_DB_URL" and conn["status"] == "ok"
    assert [t["name"] for t in conn["schema"]["tables"]] == ["claims"]
    assert "url" not in conn and "password" not in conn
    entry = vault.get_secret("CLAIMS_DB_URL")
    assert entry is not None and entry["kind"] == "connection_string"
    assert store.url_for("CLAIMS_DB") == f"sqlite:///{dbs}"
    listed = json.dumps(store.list_connections() + store.catalogue())
    assert "sqlite:///" not in listed and "_URL\"" not in json.dumps(store.catalogue())
    assert store.catalogue()[0]["tables"] == ["claims"]
    assert "claims(" in store.schema_text("CLAIMS_DB") and "policy_id" in store.describe("CLAIMS_DB")


def test_query_database_is_read_only_unless_the_connection_is_read_write(dbs):
    _connect(dbs)
    read = json.loads(tools.query_database("CLAIMS_DB", "SELECT id FROM claims WHERE policy_id = :p", {"p": "P1"}))
    assert read["status"] == "success" and [r["id"] for r in read["data"]["rows"]] == [1, 2]
    refused = json.loads(tools.query_database("CLAIMS_DB", "UPDATE claims SET status = 'paid' WHERE id = 1"))
    assert refused["status"] == "error" and "read-only" in refused["message"]
    assert json.loads(tools.query_database("CLAIMS_DB", "DROP TABLE claims"))["status"] == "error"
    assert _rows(dbs, "SELECT status FROM claims WHERE id = 1") == [("open",)]
    _connect(dbs, name="claims rw", access="read_write")
    wrote = json.loads(tools.query_database("CLAIMS_RW", "UPDATE claims SET status = 'paid' WHERE id = 1"))
    assert wrote["status"] == "success" and wrote["data"]["affected_rows"] == 1
    assert _rows(dbs, "SELECT status FROM claims WHERE id = 1") == [("paid",)]
    unknown = json.loads(tools.query_database("NOPE_DB", "SELECT 1"))
    assert unknown["error_type"] == "not_found" and "CLAIMS_DB" in unknown["message"]


# --------------------------------------------------------------------------- query activities
_CLAIM_INPUT = {"type": "object", "required": ["claim"], "properties": {
    "claim": {"type": "object", "properties": {"policy_id": {"type": "string"}}}}}


def test_query_activities_fit_the_data_contract(dbs):
    _connect(dbs)
    assert queries.check_param_map("SELECT * FROM claims WHERE policy_id = :pid", {"pid": "claim.policy_id"},
                                   _CLAIM_INPUT) == []
    problems = queries.check_param_map("SELECT * FROM claims WHERE policy_id = :pid", {"pid": "claim.nope", "x": "y"},
                                       _CLAIM_INPUT)
    assert any("claim.nope" in p for p in problems) and any(":x" in p for p in problems)
    q = queries.save("CLAIMS_DB", "SELECT id, amount FROM claims WHERE policy_id = :pid ORDER BY id",
                     "Claims of a policy", _CLAIM_INPUT, None, "many", {"pid": "claim.policy_id"}, "history.claims",
                     name_hint="Load claims")
    assert q["name"] == "dbq_load_claims" and q["mode"] == "read"
    out = queries.execute(q["name"], {"claim": {"policy_id": "P1"}})
    assert out["status"] == "success"
    assert out["data"] == {"history": {"claims": [{"id": 1, "amount": 120.5}, {"id": 2, "amount": 80}]}}
    assert queries.execute(q["name"], {"claim": {}})["error_type"] == "validation_error"
    again = queries.save("CLAIMS_DB", "SELECT id, amount FROM claims WHERE policy_id = :pid ORDER BY id", "",
                         _CLAIM_INPUT, None, "many", {"pid": "claim.policy_id"}, "history.claims")
    assert again["name"] == q["name"]  # the same statement and mapping is reused
    spec = queries.tool_spec(q["name"])
    assert spec["function"]["parameters"] == _CLAIM_INPUT
    assert queries.catalogue_entry(q)["purpose"] == "activity" and queries.catalogue_entry(q)["kind"] == "database"
    with pytest.raises(queries.QueryError):
        queries.save("CLAIMS_DB", "UPDATE claims SET status = 'x'", "write on read-only")
    with pytest.raises(queries.QueryError):
        queries.save("CLAIMS_DB", "SELECT * FROM claims WHERE id = :id", "unmapped", _CLAIM_INPUT, param_map={})


def test_a_write_never_runs_during_a_dry_run(dbs):
    _connect(dbs, access="read_write")
    q = queries.save("CLAIMS_DB", "UPDATE claims SET status = 'closed' WHERE policy_id = :pid", "Close claims",
                     _CLAIM_INPUT, None, "many", {"pid": "claim.policy_id"}, "result")
    assert q["mode"] == "write"
    with dry_run.enabled():
        stubbed = queries.execute(q["name"], {"claim": {"policy_id": "P2"}})
        tool = json.loads(tools.query_database("CLAIMS_DB", "UPDATE claims SET status = 'closed' WHERE id = 3"))
    assert stubbed["data"]["dry_run"] is True and tool["data"]["dry_run"] is True
    assert _rows(dbs, "SELECT status FROM claims WHERE id = 3") == [("open",)]
    real = queries.execute(q["name"], {"claim": {"policy_id": "P2"}})
    assert real["data"] == {"result": {"affected_rows": 1}}
    assert _rows(dbs, "SELECT status FROM claims WHERE id = 3") == [("closed",)]


# --------------------------------------------------------------------------- the prerequisite question
_RAW = {"reasoning": "Tickets go to Jira; claims are read from the claims database.", "items": [
    {"category": "integration", "service": "Jira", "label": "Jira", "operations": ["create an issue"],
     "why": "Files a ticket", "used_by": ["file_ticket"]},
    {"category": "credential", "name": "jira api token", "label": "Jira API token", "service": "Jira",
     "kind": "api_key", "integration": "jira", "used_by": ["file_ticket"]},
    {"category": "database", "name": "claims", "label": "Claims database", "engine": "sqlite", "tables": ["claims"],
     "access": "read_only", "connection_match": "claims db", "used_by": ["load_claims", "triage"]},
]}

_JIRA = {"id": "c-jira", "name": "jira", "title": "Jira", "description": "Jira Cloud issues and projects",
         "is_authenticated": True, "active": True}


def _jira_ctx(sink=None):
    ctx = PipelineContext(query="Triage new claims and file a Jira ticket for the suspicious ones", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="Triage claims", workflow_name="claims_triage", capabilities=[
        CapabilitySpec(id="load_claims", name="Load claims", kind="activity", purpose="Read the policy's claims"),
        CapabilitySpec(id="triage", name="Triage", kind="agent", purpose="Judge the claim"),
        CapabilitySpec(id="file_ticket", name="File ticket", kind="activity", purpose="Open a Jira issue")])
    ctx.event_queue = sink
    return ctx


@pytest.fixture
def connectors(monkeypatch):
    calls = {"tools": []}

    async def list_connectors(*a, **kw):
        return {"items": [_JIRA, {"id": "c-docs", "name": "docs", "title": "Docs", "description": "Documents"}]}

    async def get_connector(cid):
        if cid != "c-jira":
            raise LookupError(cid)
        return dict(_JIRA)

    async def list_connector_tools(cid, credentials_name=None):
        calls["tools"].append(cid)
        return [{"name": "create_issue"}, {"name": "search_issues"}]

    monkeypatch.setattr(connector_service, "list_connectors", list_connectors)
    monkeypatch.setattr(connector_service, "get_connector", get_connector)
    monkeypatch.setattr(connector_service, "list_connector_tools", list_connector_tools)
    return calls


@pytest.fixture
def analysed(monkeypatch):
    seen = {}

    async def decide(client, model, system, user, phase="decision", **kw):
        assert phase == "prerequisite_analysis"
        seen["system"], seen["user"] = system, user
        return json.dumps(_RAW)

    monkeypatch.setattr(decision, "decide", decide)
    return seen


def test_integrations_and_databases_are_parsed_only_when_asked_for(dbs):
    plain = analysis.parse_items(_RAW["items"], ask_information=True)
    assert [i.key for i in plain] == ["JIRA_API_TOKEN"] and plain[0].integration == ""
    full = analysis.parse_items(_RAW["items"], ask_information=True, ask_integrations=True)
    by_key = {i.key: i for i in full}
    assert set(by_key) == {"integration_jira", "JIRA_API_TOKEN", "CLAIMS_DB"}
    assert by_key["JIRA_API_TOKEN"].integration == "integration_jira"
    db = by_key["CLAIMS_DB"]
    assert db.engine == "sqlite" and db.tables == ["claims"] and db.access == "read_only"
    assert db.connection_name == "CLAIMS_DB" and not db.sensitive
    assert by_key["integration_jira"].operations == ["create an issue"]


def test_a_connector_answer_makes_the_integrations_credentials_not_needed(dbs, connectors):
    items = analysis.parse_items(_RAW["items"], True, ask_integrations=True)
    run(resolve.attach_integration_candidates(items, [_JIRA]))
    by_key = {i.key: i for i in items}
    assert by_key["integration_jira"].connectors[0]["id"] == "c-jira"
    problems = run(ask.apply_answers(items, [{"key": "integration_jira", "action": "connector", "connector_id": "c-jira"},
                                             {"key": "JIRA_API_TOKEN", "action": "connector", "connector_id": "c-jira"},
                                             {"key": "CLAIMS_DB", "action": "text", "value": "x"}]))
    assert len(problems) == 2  # a credential cannot use a connector; a database is not typed in
    assert by_key["integration_jira"].status == "connector" and by_key["integration_jira"].connector_name == "Jira"
    assert by_key["JIRA_API_TOKEN"].status == "not_needed" and not by_key["JIRA_API_TOKEN"].needed
    run(ask.apply_answers(items, [{"key": "integration_jira", "action": "code"}]))
    assert by_key["integration_jira"].status == "code" and by_key["JIRA_API_TOKEN"].status == "pending"
    missing = run(ask.apply_answers(items, [{"key": "integration_jira", "action": "connector", "connector_id": "gone"}]))
    assert missing and "no longer exists" in missing[0]


def test_unattended_integrations_become_code_and_databases_are_deferred(dbs):
    items = analysis.parse_items(_RAW["items"], True, ask_integrations=True)
    resolve.settle_unattended(items)
    by_key = {i.key: i for i in items}
    assert by_key["integration_jira"].status == "code" and by_key["integration_jira"].auto
    assert by_key["CLAIMS_DB"].status == "deferred"
    assert by_key["JIRA_API_TOKEN"].status == "deferred"  # code needs the credential later
    connected = analysis.parse_items(_RAW["items"], True, ask_integrations=True)
    jira = next(i for i in connected if i.category == "integration")
    jira.connectors = [{"id": "c-jira", "name": "Jira", "authenticated": True, "match": 1.0}]
    resolve.settle_unattended(connected)
    assert jira.status == "connector"
    assert next(i for i in connected if i.key == "JIRA_API_TOKEN").status == "not_needed"


def test_the_plan_follows_the_answers(dbs, connectors, analysed):
    _connect(dbs)
    sink = FakeRun([{"choice": "continue", "data": {"answers": [
        {"key": "integration_jira", "action": "connector", "connector_id": "c-jira"}]}}])
    ctx = _jira_ctx(sink)
    reached = {}

    async def done(c):
        reached["yes"] = True
        return c

    run(BuildPrerequisitesLayer("workflow").process(ctx, done))
    assert reached
    assert "CONNECTOR CATALOGUE" in analysed["user"] and "c-jira" in analysed["user"]
    assert "DATABASE CATALOGUE" in analysed["user"] and "CLAIMS_DB" in analysed["user"]
    assert "sqlite:///" not in analysed["user"]  # names and tables only, never a URL
    items = {i["key"]: i for i in ctx.metadata[METADATA_KEY]["items"]}
    assert items["CLAIMS_DB"]["status"] == "database" and items["CLAIMS_DB"]["auto"]  # exact, connected match
    assert items["integration_jira"]["status"] == "connector"
    assert items["JIRA_API_TOKEN"]["status"] == "not_needed"
    caps = {c.id: c for c in ctx.workflow_spec.capabilities}
    assert caps["file_ticket"].kind == "connector" and caps["file_ticket"].connector_id == "c-jira"
    inv = ctx.workflow_spec.inventory
    assert inv["connector_ids"] == ["c-jira"] and "create_issue" in inv["connector_descriptions"]
    assert connectors["tools"] == ["c-jira"]
    steps = ctx.metadata[apply.DATABASE_STEPS_KEY]
    assert list(steps) == ["load_claims"] and steps["load_claims"]["connection"] == "CLAIMS_DB"
    assert caps["load_claims"].kind == "activity" and caps["triage"].kind == "agent"
    triage = AgentSpec(agent_name="triage", tools=["web_search"], connectors=[])
    apply.equip_agent_spec(ctx, triage, "triage")
    assert triage.tools == ["web_search", "query_database", "describe_database"] and triage.connectors == []
    ticket = AgentSpec(agent_name="ticket", tools=[], connectors=[])
    apply.equip_agent_spec(ctx, ticket, "file_ticket")
    assert ticket.connectors == ["c-jira"] and ticket.tools == []
    text = apply.database_instructions(ctx, "triage")
    assert 'connection="CLAIMS_DB"' in text and "read-only" in text


def test_an_unconnected_database_makes_its_steps_agents(dbs, connectors, analysed):
    ctx = _jira_ctx(None)  # nobody can be asked, and CLAIMS_DB is not connected
    run(BuildPrerequisitesLayer("workflow").process(ctx, lambda c: asyncio.sleep(0, c)))
    caps = {c.id: c for c in ctx.workflow_spec.capabilities}
    assert caps["load_claims"].kind == "agent" and caps["load_claims"].agent_needs_tools
    items = {i["key"]: i for i in ctx.metadata[METADATA_KEY]["items"]}
    assert items["CLAIMS_DB"]["status"] == "deferred"
    # the one authenticated, exactly matching connector is certain, so it is used even unattended
    assert items["integration_jira"]["status"] == "connector" and caps["file_ticket"].kind == "connector"
    assert apply.DATABASE_STEPS_KEY not in ctx.metadata
    assert "not connected yet" in apply.database_instructions(ctx, "load_claims")


# --------------------------------------------------------------------------- the database step
def test_a_database_step_becomes_a_tested_query(dbs, monkeypatch):
    _connect(dbs)
    ctx = _jira_ctx()
    ctx.metadata[apply.DATABASE_STEPS_KEY] = {"load_claims": {"connection": "CLAIMS_DB", "access": "read_only",
                                                              "tables": ["claims"], "label": "Claims database"}}
    monkeypatch.setattr(data_contract_layer, "input_schema_for", lambda spec, cid: _CLAIM_INPUT)
    monkeypatch.setattr(data_contract_layer, "output_schema_for", lambda spec, cid: None)
    prompts = []
    answers = [
        {"sql": "SELECT id, amount FROM claim WHERE policy_id = :pid", "param_map": {"pid": "claim.policy_id"},
         "returns": "many", "output_path": "history", "description": "Claims of the policy"},
        {"sql": "SELECT id, amount FROM claims WHERE policy_id = :pid", "param_map": {"pid": "claim.policy_id"},
         "returns": "many", "output_path": "history", "description": "Claims of the policy"},
    ]

    async def decide(client, model, system, user, phase="decision", **kw):
        assert phase == "database_query"
        prompts.append(user)
        return json.dumps(answers.pop(0))

    monkeypatch.setattr(decision, "decide", decide)
    run(DatabaseQueryLayer().process(ctx, lambda c: asyncio.sleep(0, c)))
    assert "SQLite" in prompts[0] and "claims(" in prompts[0] and "ACCESS: read_only" in prompts[0]
    assert "YOUR PREVIOUS STATEMENT FAILED" in prompts[1] and "claim" in prompts[1].split("FAILED")[1]
    name = ctx.metadata[BINDINGS_KEY]["load_claims"]
    assert ctx.metadata["activity_bindings"]["load_claims"] == name and name.startswith("dbq_")
    saved = queries.get(name)
    assert "FROM claims" in saved["sql"] and saved["capability_id"] == "load_claims"
    assert saved["workflow_name"] == "claims_triage"
    acts = ctx.workflow_spec.inventory["activities"]
    assert [a["name"] for a in acts] == [name] and acts[0]["required"] == ["claim"]
    assert queries.execute(name, {"claim": {"policy_id": "P2"}})["data"] == {"history": [{"id": 3, "amount": 10}]}


def test_a_step_with_no_sound_statement_goes_to_an_agent(dbs, monkeypatch):
    _connect(dbs)
    ctx = _jira_ctx()
    ctx.metadata[apply.DATABASE_STEPS_KEY] = {"load_claims": {"connection": "CLAIMS_DB", "tables": ["claims"]}}

    async def decide(client, model, system, user, phase="decision", **kw):
        return json.dumps({"sql": "DELETE FROM claims", "param_map": {}})

    monkeypatch.setattr(decision, "decide", decide)
    run(DatabaseQueryLayer().process(ctx, lambda c: asyncio.sleep(0, c)))
    cap = next(c for c in ctx.workflow_spec.capabilities if c.id == "load_claims")
    assert cap.kind == "agent" and cap.agent_needs_tools
    assert ctx.metadata["build_issues"][0]["code"] == "database.handed_to_agent"
    assert _rows(dbs, "SELECT COUNT(*) FROM claims") == [(3,)]


# --------------------------------------------------------------------------- export
def test_the_export_carries_the_database_and_its_queries(dbs, vault):  # noqa: F811
    from app.services import workflow_packager as packager
    from app.services.workflow_engine.models import DeploymentSetup, StepType, WorkflowDefinition, WorkflowStep

    _connect(dbs)
    q = queries.save("CLAIMS_DB", "SELECT id FROM claims WHERE policy_id = :pid", "Claims of a policy", _CLAIM_INPUT,
                     None, "many", {"pid": "claim.policy_id"}, "history", name_hint="load claims")
    wf = WorkflowDefinition(name="claims_triage", steps=[
        WorkflowStep(id="load_claims", type=StepType.TOOL, config={"tool_name": q["name"], "arguments": {}})],
        entry_step="load_claims")
    manifest = packager.build_deployment_manifest(wf, client=object())
    assert [d.name for d in manifest.databases] == ["CLAIMS_DB"]
    d = manifest.databases[0]
    assert d.secret_name == "CLAIMS_DB_URL" and d.queries == [{"name": q["name"]}]
    assert d.used_by == ["step 'load_claims'"] and d.access == "read_only"
    field = next(f for f in manifest.setup if f.key == "CLAIMS_DB_URL")
    assert field.group == "database" and field.secret and field.in_vault
    blob = packager.build_package_zip(wf, manifest, DeploymentSetup(env={"DEPLOYMENT_NAME": "claims-worker"},
                                                                     use_vault=True))
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        env = zf.read(".env").decode("utf-8")
        template = zf.read(".env.template").decode("utf-8")
        seed = json.loads(zf.read("backend/seed/databases.json"))
    assert f"CLAIMS_DB_URL=sqlite:///{dbs}" in env  # filled from the vault
    assert "CLAIMS_DB_URL=\n" in template or template.rstrip().endswith("CLAIMS_DB_URL=")
    assert [c["name"] for c in seed["connections"]] == ["CLAIMS_DB"]
    assert "sqlite:///" not in json.dumps(seed["connections"]) and "url" not in seed["connections"][0]
    assert seed["connections"][0]["schema_snapshot"]["tables"][0]["name"] == "claims"
    assert [s["name"] for s in seed["queries"]] == [q["name"]] and seed["queries"][0]["param_map"] == {
        "pid": "claim.policy_id"}
    assert portable.connections_in_text('Use connection="CLAIMS_DB" for claims', ["CLAIMS_DB", "OTHER_DB"]) == [
        "CLAIMS_DB"]
