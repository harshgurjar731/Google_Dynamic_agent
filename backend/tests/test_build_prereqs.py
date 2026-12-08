"""Build prerequisites (app.build_prereqs) are worked out and settled before anything is built: certain vault
matches are used without asking, everything else is asked about, answers never carry secret values, and what was
settled reaches the specifications. The model analysis is stubbed; the vault is a temporary database."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.build_prereqs import analysis, ask, guidance, resolve
from app.build_prereqs.code_check import CodeCheck
from app.build_prereqs.layer import STOPPED_KEY, BuildPrerequisitesLayer
from app.build_prereqs.models import METADATA_KEY, PrereqItem
from app.config import settings
from app.core import decision
from app.core.context import PipelineContext
from app.core.specs import CodeNeed, CodeRequirement, WorkflowSpec, CapabilitySpec
from app.vault import crypto
from app.vault import store as vault_store

SECRET = "crm-secret-value-0123456789"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def vault(monkeypatch):
    """A temporary vault database with a test key."""
    __import__("app.vault.models")
    path = os.path.join(tempfile.mkdtemp(prefix="prereq_"), "v.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setenv("VAULT_MASTER_KEYS", Fernet.generate_key().decode("ascii"))
    monkeypatch.delenv("VAULT_ADMIN_TOKEN", raising=False)
    for name, value in (("VAULT_ENABLED", True), ("VAULT_ENV_FALLBACK", False), ("PREREQ_CHECK_ENABLED", True),
                        ("PREREQ_ASK_INTEGRATIONS", False), ("PREREQ_ASK_FOR_INFORMATION", True),
                        ("PREREQ_AUTO_USE_VAULT", True), ("PREREQ_UNATTENDED_POLICY", "proceed"),
                        ("PREREQ_ASK_WHEN_SATISFIED", False), ("PREREQ_CODE_CHECK", True)):
        monkeypatch.setattr(settings, name, value, raising=False)
    crypto.reset()
    yield vault_store
    crypto.reset()
    engine.dispose()


class FakeRun:
    """An event sink that answers questions from a script (each entry is the answer dict)."""

    def __init__(self, script=()):
        self.script = list(script)
        self.asked = []
        self.events = []
        self.id = "run-1"

    def put_nowait(self, event):
        self.events.append(event)

    def emit(self, event, data=None):
        self.events.append((event, data))

    async def ask(self, kind, payload, options, default):
        self.asked.append((kind, payload))
        return self.script.pop(0) if self.script else {"choice": default}

    def dump(self):
        return json.dumps([getattr(e, "data", e) for e in self.events], default=str)


ANALYSIS = {"reasoning": "It reads the CRM and needs the company name.", "items": [
    {"category": "credential", "name": "acme crm token", "label": "Acme CRM token", "service": "Acme CRM",
     "kind": "api_key", "why": "Looks up customers", "used_by": ["lookup", "unknown_step"]},
    {"category": "information", "key": "company name", "label": "Company name", "default": "Acme Ltd"},
    {"category": "rumour", "name": "X"},
    {"category": "credential", "name": "ACME_CRM_TOKEN", "used_by": ["report"]},
]}


@pytest.fixture
def analysed(monkeypatch):
    state = {"answer": ANALYSIS}

    async def decide(client, model, system, user, phase="decision", **kw):
        assert phase == "prerequisite_analysis"
        if isinstance(state["answer"], Exception):
            raise state["answer"]
        return json.dumps(state["answer"])

    monkeypatch.setattr(decision, "decide", decide)
    return state


def _workflow_ctx(event_queue=None):
    ctx = PipelineContext(query="Look up customers in the CRM", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="Look up customers", capabilities=[
        CapabilitySpec(id="lookup", name="Lookup", kind="agent"), CapabilitySpec(id="report", name="Report",
                                                                                kind="agent")])
    ctx.event_queue = event_queue
    return ctx


async def _done(ctx):
    ctx.metadata["reached_next"] = True
    return ctx


def _items(ctx):
    return {i["key"]: i for i in ctx.metadata[METADATA_KEY]["items"]}


# --------------------------------------------------------------------------- parsing and guidance
def test_parse_items_cleans_the_models_answer(vault):
    items = analysis.parse_items(ANALYSIS["items"], ask_information=True, known_steps=["lookup", "report"])
    assert [i.key for i in items] == ["ACME_CRM_TOKEN", "info_company_name"]
    token = items[0]
    assert token.name == "ACME_CRM_TOKEN" and token.secret_kind == "api_key" and token.sensitive
    assert token.used_by == ["lookup", "report"]  # unknown steps dropped, duplicates merged
    assert items[1].default == "Acme Ltd" and not items[1].sensitive
    without_info = analysis.parse_items(ANALYSIS["items"], ask_information=False)
    assert [i.key for i in without_info] == ["ACME_CRM_TOKEN"]
    endpoint = analysis.parse_items([{"category": "endpoint", "name": "crm base url"}], True)[0]
    assert endpoint.name == "CRM_BASE_URL" and endpoint.secret_kind == "url"


def test_the_system_prompt_formats():
    plain = analysis.system_prompt(False)
    full = analysis.system_prompt(True, True)
    assert "{" not in plain.replace("{{", "").split("\n")[0]
    assert analysis._INFORMATION_RULE.strip()[:40] in full and analysis._INFORMATION_RULE.strip()[:40] not in plain
    assert analysis._INTEGRATION_RULE.strip()[:40] in full and analysis._INTEGRATION_RULE.strip()[:40] not in plain


def test_guidance_tells_the_spec_author_the_exact_vault_names():
    ctx = PipelineContext(query="q", client=None)
    vaulted = PrereqItem(key="ACME_CRM_TOKEN", label="Acme CRM token", name="ACME_CRM_TOKEN", status="vault")
    later = PrereqItem(key="CRM_BASE_URL", category="endpoint", label="CRM URL", name="CRM_BASE_URL",
                       status="deferred")
    info = PrereqItem(key="info_company_name", category="information", label="Company name", status="answered",
                      value="Acme Ltd")
    skipped = PrereqItem(key="MAPS_KEY", label="Maps key", service="Maps", name="MAPS_KEY", status="skipped",
                         instruction="Use postcodes only")
    ctx.metadata[METADATA_KEY] = {"items": [i.as_dict() for i in (vaulted, later, info, skipped)]}
    block = guidance.block(ctx)
    assert block.startswith("## Build prerequisites")
    assert "the secret `ACME_CRM_TOKEN`;" in block and "`CRM_BASE_URL` (to be added before the first run)" in block
    assert "The user stated — Company name: Acme Ltd" in block
    assert "Do NOT use Maps: Maps key was not provided. Instead: Use postcodes only" in block
    code = guidance.code_guidance(ctx)
    assert any("kwargs['_secrets']['ACME_CRM_TOKEN']" in line for line in code)
    assert guidance.settled_names(ctx) == {"ACME_CRM_TOKEN": "vault", "CRM_BASE_URL": "deferred", "MAPS_KEY": "skipped"}


# --------------------------------------------------------------------------- vault matches and answers
def test_a_certain_vault_match_is_used_without_asking(vault, analysed):
    entry = vault.create_secret("ACME_CRM_TOKEN", SECRET, service="Acme CRM")
    analysed["answer"] = {"items": [ANALYSIS["items"][0]]}
    sink = FakeRun()
    ctx = _workflow_ctx(sink)
    run(BuildPrerequisitesLayer("workflow").process(ctx, _done))
    item = _items(ctx)["ACME_CRM_TOKEN"]
    assert item["status"] == "vault" and item["auto"] and item["secret_id"] == entry["id"]
    assert sink.asked == []  # the layer does not ask when the vault covers everything
    assert ctx.metadata["reached_next"] and SECRET not in sink.dump()
    assert ctx.layer_summary("workflow_prerequisites") == "1 prerequisite(s): 1 from the vault"


def test_answers_never_carry_a_value_for_code(vault):
    token = PrereqItem(key="ACME_CRM_TOKEN", label="Acme CRM token", name="ACME_CRM_TOKEN")
    info = PrereqItem(key="info_company_name", category="information", label="Company name")
    problems = run(ask.apply_answers([token, info], [
        {"key": "ACME_CRM_TOKEN", "action": "text", "value": SECRET},
        {"key": "info_company_name", "action": "text", "value": "Acme Ltd"},
        {"key": "nope", "action": "text", "value": "x"}, {"key": "info_company_name", "action": "explode"}]))
    assert problems == ["Acme CRM token: type it into the vault instead — values for code are never passed as "
                        "plain answers."]
    assert token.status == "pending" and token.value is None and info.value == "Acme Ltd"
    token.value = SECRET
    assert token.public()["value"] is None  # never sent to the browser either


def test_when_the_layer_asks_the_answer_stores_only_a_vault_reference(vault, analysed):
    entry = vault.create_secret("CRM_PROD_KEY", SECRET, service="Other")
    sink = FakeRun([{"choice": "continue", "data": {"answers": [
        {"key": "ACME_CRM_TOKEN", "action": "vault", "secret_id": entry["id"]},
        {"key": "info_company_name", "action": "text", "value": "Acme Group"}]}}])
    ctx = _workflow_ctx(sink)
    run(BuildPrerequisitesLayer("workflow").process(ctx, _done))
    kind, question = sink.asked[0]
    assert kind == "prerequisites" and question["title"] == "This workflow needs 2 thing(s) from you before it is built"
    items = _items(ctx)
    assert items["ACME_CRM_TOKEN"]["status"] == "vault" and items["ACME_CRM_TOKEN"]["name"] == "CRM_PROD_KEY"
    assert items["ACME_CRM_TOKEN"]["value"] is None and not items["ACME_CRM_TOKEN"]["auto"]
    assert items["info_company_name"]["value"] == "Acme Group"
    assert SECRET not in json.dumps(ctx.metadata[METADATA_KEY]) and SECRET not in sink.dump()


# --------------------------------------------------------------------------- stopping and policy
def test_cancelling_stops_before_anything_is_built(vault, analysed):
    sink = FakeRun([{"choice": "cancel"}])
    ctx = _workflow_ctx(sink)
    run(BuildPrerequisitesLayer("workflow").process(ctx, _done))
    assert ctx.metadata[STOPPED_KEY] is True and ctx.error.startswith("Stopped before building, at your request")
    assert any(getattr(e, "event", None) == "fatal_error" for e in sink.events)
    assert ctx.metadata["reached_next"]  # the workflow layers see ctx.error and do nothing


def test_an_agent_stop_short_circuits(vault, analysed):
    ctx = PipelineContext(query="Build me a CRM agent", client=object())
    ctx.event_queue = FakeRun([{"choice": "cancel"}])
    out = run(BuildPrerequisitesLayer("agent").process(ctx, _done))
    assert out is ctx and "reached_next" not in ctx.metadata and ctx.metadata[STOPPED_KEY]


def test_the_unattended_policy_applies(vault, analysed, monkeypatch):
    ctx = _workflow_ctx(None)
    run(BuildPrerequisitesLayer("workflow").process(ctx, _done))
    items = _items(ctx)
    assert items["ACME_CRM_TOKEN"]["status"] == "deferred" and items["ACME_CRM_TOKEN"]["auto"]
    assert items["info_company_name"]["status"] == "answered" and items["info_company_name"]["value"] == "Acme Ltd"
    analysed["answer"] = {"items": [{**ANALYSIS["items"][1], "default": ""}]}
    ctx = _workflow_ctx(None)
    run(BuildPrerequisitesLayer("workflow").process(ctx, _done))
    assert _items(ctx)["info_company_name"]["instruction"] == resolve._INFO_SKIP
    monkeypatch.setattr(settings, "PREREQ_UNATTENDED_POLICY", "stop")
    analysed["answer"] = ANALYSIS
    ctx = _workflow_ctx(None)
    run(BuildPrerequisitesLayer("workflow").process(ctx, _done))
    assert ctx.metadata[STOPPED_KEY] and "Not built: it needs Acme CRM token" in ctx.error


def test_a_failed_analysis_never_blocks_the_build(vault, analysed):
    analysed["answer"] = RuntimeError("model down")
    ctx = _workflow_ctx(FakeRun())
    run(BuildPrerequisitesLayer("workflow").process(ctx, _done))
    assert ctx.metadata["reached_next"] and STOPPED_KEY not in ctx.metadata and ctx.error is None
    assert ctx.layer_summary("workflow_prerequisites") == "Check failed: model down"


# --------------------------------------------------------------------------- R4b, the credential check
def _code_ctx(sink=None, settled=()):
    from app.layers.codegen.layers import RequirementContext
    from app.layers.codegen.profiles import PROFILES

    owner = PipelineContext(query="q", client=None)
    owner.event_queue = sink
    owner.metadata[METADATA_KEY] = {"items": [i.as_dict() for i in settled]}
    req = CodeRequirement.from_dict({"name": "crm_lookup", "description": "Look up a customer in the CRM.",
                                     "secrets": ["CRM_TOKEN"], "api_details": "GET with header CRM_TOKEN"})
    ctx = RequirementContext(need=CodeNeed(purpose="tool", origin="explicit", intent="crm lookup"),
                             profile=PROFILES["tool"], code_check=CodeCheck(owner))
    ctx.requirement = req
    return ctx, owner


def test_r4b_renames_to_the_vault_entry_the_user_picks(vault):
    from app.layers.codegen.layers import CredentialCheckLayer

    entry = vault.create_secret("ACME_CRM_TOKEN", SECRET, service="Acme CRM")
    sink = FakeRun([{"choice": "continue", "data": {"answers": [
        {"key": "CRM_TOKEN", "action": "vault", "secret_id": entry["id"]}]}}])
    ctx, owner = _code_ctx(sink)
    run(CredentialCheckLayer().run(ctx))
    assert ctx.requirement.secrets == ["ACME_CRM_TOKEN"]
    assert ctx.requirement.api_details == "GET with header ACME_CRM_TOKEN"
    assert ctx.resolution is None and ctx.issues == []
    assert ctx.code_check.settled("CRM_TOKEN")  # remembered under the name the spec used


def test_r4b_skip_sends_the_spec_back_without_the_service(vault):
    from app.layers.codegen.layers import CredentialCheckLayer

    sink = FakeRun([{"choice": "continue", "data": {"answers": [
        {"key": "CRM_TOKEN", "action": "skip", "instruction": "Read the exported CSV instead"}]}}])
    ctx, _ = _code_ctx(sink)
    run(CredentialCheckLayer().run(ctx))
    assert "Do not use CRM_TOKEN: the user chose to proceed without it. Instead: Read the exported CSV instead" \
        in ctx.need.guidance
    assert ctx.issues and "CRM_TOKEN, which the user will not provide" in ctx.issues[0]


def test_r4b_names_already_settled_pass_silently(vault):
    from app.layers.codegen.layers import CredentialCheckLayer

    settled = PrereqItem(key="CRM_TOKEN", name="CRM_TOKEN", status="vault")
    sink = FakeRun()
    ctx, _ = _code_ctx(sink, settled=[settled])
    run(CredentialCheckLayer().run(ctx))
    assert sink.asked == [] and ctx.requirement.secrets == ["CRM_TOKEN"] and ctx.resolution is None


def test_r4b_an_unattended_stop_blocks_the_build(vault, monkeypatch):
    from app.layers.codegen.layers import CredentialCheckLayer

    monkeypatch.setattr(settings, "PREREQ_UNATTENDED_POLICY", "stop")
    ctx, _ = _code_ctx(None)
    run(CredentialCheckLayer().run(ctx))
    assert ctx.resolution.status == "blocked" and ctx.resolution.reason == "prerequisites"
    assert "Settings → Vault" in ctx.resolution.message


# --------------------------------------------------------------------------- pipelines and synthesis
def test_the_chat_and_workflow_pipelines_check_prerequisites_before_building():
    from app.layers import chat_pipeline, workflow_pipeline

    chat = [m["name"] for m in chat_pipeline.flat_manifest()]
    assert chat.index("agent_prerequisites") < chat.index("capability_gap")
    flow = [m["name"] for m in workflow_pipeline.flat_manifest()]
    assert flow.index("workflow_prerequisites") < flow.index("activity_gap")


@pytest.fixture
def synthesis(vault, analysed, monkeypatch):
    import app.dependencies as deps
    from app.services import tool_registry
    from app.services.tool_resolver import tool_resolver

    calls = []
    state = {"result": {"status": "approved", "tool_name": "crm_lookup", "message": "Built"}}

    async def synthesize_from_task(task, purpose="tool", on_event=None, guidance=None, code_check=None):
        calls.append({"task": task, "purpose": purpose, "guidance": guidance, "code_check": code_check})
        return dict(state["result"])

    async def refresh():
        return None

    monkeypatch.setattr(deps, "get_ai_client", lambda *a, **k: object())
    monkeypatch.setattr(tool_resolver, "synthesize_from_task", synthesize_from_task)
    monkeypatch.setattr(tool_registry, "refresh_dynamic_tools", refresh)
    analysed["answer"] = {"items": [ANALYSIS["items"][0]]}
    return calls, state


def test_synthesis_asks_before_generating_and_passes_on_what_was_settled(synthesis, vault):
    from app.runs import runners

    calls, _ = synthesis
    entry = vault.create_secret("CRM_PROD_KEY", SECRET, service="Other")
    live = FakeRun([{"choice": "continue", "data": {"answers": [
        {"key": "ACME_CRM_TOKEN", "action": "vault", "secret_id": entry["id"]}]}}])
    outcome = run(runners.synthesis(live, "Look up a customer in Acme CRM"))
    assert outcome.status != "cancelled" and live.asked and len(calls) == 1
    assert "kwargs['_secrets']['CRM_PROD_KEY']" in calls[0]["guidance"]
    assert calls[0]["code_check"].settled("CRM_PROD_KEY")
    assert SECRET not in live.dump()


def test_synthesis_stopped_at_prerequisites_builds_nothing(synthesis):
    from app.runs import runners

    calls, _ = synthesis
    outcome = run(runners.synthesis(FakeRun([{"choice": "cancel"}]), "Look up a customer"))
    assert outcome.status == "cancelled" and calls == []
    assert outcome.result["prerequisites"]["stopped"] is True


def test_synthesis_stopped_at_the_code_check_is_cancelled_not_failed(synthesis, vault):
    from app.runs import runners

    calls, state = synthesis
    vault.create_secret("ACME_CRM_TOKEN", SECRET, service="Acme CRM")
    state["result"] = {"status": "blocked", "reason": "prerequisites",
                       "message": "Not built: you stopped it at the credential check."}
    outcome = run(runners.synthesis(FakeRun(), "Look up a customer"))
    assert len(calls) == 1 and outcome.status == "cancelled"
    assert outcome.error == "Not built: you stopped it at the credential check."
    state["result"] = {"status": "failed", "message": "syntax error"}
    assert run(runners.synthesis(FakeRun(), "Look up a customer")).status == "failed"


# --------------------------------------------------------------------------- route
def test_the_tool_requirements_route(vault, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.services.tool_resolver import tool_resolver

    vault.create_secret("ACME_CRM_TOKEN", SECRET, service="Acme CRM")

    async def list_tools():
        return [{"name": "crm_lookup", "spec": {"secrets": ["ACME_CRM_TOKEN", "MISSING_KEY"]}}]

    monkeypatch.setattr(tool_resolver, "list_tools", list_tools)
    body = TestClient(app).get("/api/vault/tool-requirements", params={"tools": "crm_lookup@2,ghost"}).json()
    assert body["missing"] == ["MISSING_KEY"]
    crm, ghost = body["tools"]
    assert crm["known"] and [(s["name"], s["source"]) for s in crm["secrets"]] == [
        ("ACME_CRM_TOKEN", "vault"), ("MISSING_KEY", None)]
    assert ghost == {"tool": "ghost", "known": False, "secrets": []}
    assert SECRET not in json.dumps(body)
