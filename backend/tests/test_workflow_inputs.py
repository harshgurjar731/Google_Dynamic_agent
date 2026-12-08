"""Workflow run inputs (workflow_inputs): the strict schema, the run-input check and document inputs. No Google Cloud."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from app.services.workflow_engine import validation
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep
from app.workflow_inputs import documents, run_input, schema


def _definition(input_schema=None, steps=None, **extra):
    return WorkflowDefinition(name="claims", entry_step="read", input_schema=input_schema or [
        {"name": "claim_form", "type": "document", "required": True},
        {"name": "amount", "type": "float", "min": 0, "max": 100000},
        {"name": "channel", "type": "string", "enum": ["web", "phone"], "required": False},
        {"name": "contact", "type": "text", "format": "email", "required": False},
        {"name": "incident", "type": "json", "required": False,
         "schema": {"type": "object", "properties": {"date": {"type": "string"}, "loss": {"type": "number"}},
                    "required": ["date"]}},
    ], steps=steps or [
        WorkflowStep(id="read", type="agent", config={"agent_id": "reader", "query_template":
                                                      "Read {{claim_form}} for {{amount}} via {{channel}}"}),
        WorkflowStep(id="check", type="agent", config={"agent_id": "checker", "query_template":
                                                       "Check {{ claim_form }} against {{step_read_output.summary}}"}),
        WorkflowStep(id="calc", type="tool", config={"tool_name": "loss_calc", "arguments": {"form": "{{claim_form}}"}}),
        WorkflowStep(id="again", type="agent", config={"agent_id": "reader", "query_template": "{{claim_form.name}}"}),
    ], **extra)


def _ref(document_id="doc-1", name="claim.pdf"):
    return schema.make_ref("lib-1", document_id, name, "application/pdf", 1200)


@pytest.fixture
def known_documents(monkeypatch):
    """The referenced documents count as uploaded, without a database."""
    monkeypatch.setattr(documents, "check_refs", lambda workflow, field, refs: [])


# --------------------------------------------------------------------------- document inputs
def test_document_inputs_are_read_by_the_agents_that_reference_them():
    definition = _definition()
    assert schema.consumer_agent_ids(definition, "claim_form") == ["reader", "checker"]  # unique, agents only
    assert schema.readers_of(definition, "claim_form") == ["read", "check", "calc", "again"]
    assert schema.consumer_agent_ids(definition, "amount") == ["reader"]


def test_accept_is_decided_by_the_extension():
    field = schema.normalise_file_field({"name": "f", "type": "file", "accept": "pdf, .docx, weird"})
    assert field["accept"] == ["pdf", "docx"] and field["multiple"] is False
    assert schema.accepts_file(field, "claim.PDF", "text/plain")
    assert not schema.accepts_file(field, "claim.txt", "application/pdf")  # the extension wins over the MIME type
    assert schema.accepts_file(field, "noext", "application/pdf")
    assert not schema.accepts_file(field, "noext", None)
    assert schema.accept_of({"name": "f"}) == schema.DEFAULT_ACCEPT
    assert schema.max_files({"multiple": True}) == schema.DEFAULT_MULTIPLE_FILES
    assert schema.max_files({"multiple": 99}) == schema.MAX_FILES_CEILING
    assert schema.max_size_mb({"max_size_mb": 500}) == schema.MAX_SIZE_CEILING_MB


# --------------------------------------------------------------------------- the run-input check
def test_a_valid_run_input_passes(known_documents):
    payload = {"claim_form": _ref(), "amount": 1200.5, "channel": "web", "contact": "a@b.co",
               "incident": {"date": "2026-01-02", "loss": None}}
    assert run_input.check(_definition(), payload) == []


def test_pasted_text_stands_in_for_the_document():
    assert run_input.check(_definition(), {"claim_form": "Claim 42: a broken window.", "amount": 10}) == []


def test_the_check_is_strict_about_unknown_keys_and_values(known_documents):
    problems = run_input.check(_definition(), {"claim_form": _ref(), "amount": -5, "channel": "fax",
                                               "contact": "nobody", "incident": {"loss": 3}, "extra": 1})
    assert problems[0].startswith("Not inputs of this workflow: extra. It accepts: claim_form, amount")
    assert "'amount' must be at least 0" in problems
    assert "'channel' must be one of: web, phone" in problems
    assert "'contact' must be an email address" in problems
    assert any(p.startswith("'incident': 'date' is a required property") for p in problems)
    assert run_input.check(_definition(), "text") == ["The run input must be a JSON object"]
    assert run_input.check(_definition(), {"claim_form": _ref(), "amount": "ten"}) == ["'amount' must be a number"]


def test_missing_and_too_many_documents_are_reported(known_documents, monkeypatch):
    assert run_input.check(_definition(), {"amount": 1}) == ["Missing required input(s): claim_form"]
    assert run_input.check(_definition(), {"claim_form": {"not": "a ref"}, "amount": 1}) == \
        ["'claim_form' must be an uploaded document (or its text pasted in)"]
    assert run_input.check(_definition(), {"claim_form": [_ref("d1"), _ref("d2")], "amount": 1}) == \
        ["'claim_form' accepts at most 1 document(s)"]
    multi = _definition([{"name": "claim_form", "type": "file", "multiple": 2}])
    # `amount` and `channel` are read by the entry step, so they stay (implicit) inputs.
    assert run_input.check(multi, {"claim_form": [_ref("d1"), _ref("d2")], "amount": "1", "channel": "web"}) == []
    # A document that was not uploaded for this workflow's input is refused.
    monkeypatch.setattr(documents, "check_refs", lambda wf, field, refs: [f"'{refs[0]['name']}' is not an uploaded "
                                                                           "document (it may have been deleted)"])
    assert run_input.check(_definition(), {"claim_form": _ref(), "amount": 1}) == \
        ["'claim_form': 'claim.pdf' is not an uploaded document (it may have been deleted)"]


def test_undeclared_entry_inputs_are_still_accepted_as_text():
    definition = _definition(input_schema=[{"name": "amount", "type": "number"}], steps=[
        WorkflowStep(id="read", type="agent", config={"query_template": "{{policy_number}} for {{amount}} "
                                                                        "{{step_x_output.y}}"})])
    assert schema.implicit_inputs(definition) == ["policy_number"]
    assert run_input.check(definition, {"amount": 2, "policy_number": "P-1"}) == []
    assert run_input.check(definition, {"amount": 2}) == ["Missing required input(s): policy_number"]


def test_check_value_skips_documents_and_checks_the_rest():
    assert run_input.check_value({"name": "f", "type": "file"}, 123) == []
    assert run_input.check_value({"name": "d", "type": "string", "format": "date"}, "2026-13-40") == \
        ["'d' must be a date (YYYY-MM-DD)"]
    assert run_input.check_value({"name": "n", "type": "integer"}, 1.5) == ["'n' must be a whole number"]
    assert run_input.check_value({"name": "p", "type": "string", "format": "currency"}, 12) == []
    assert run_input.check_value({"name": "l", "type": "array", "items": {"type": "number"}}, [1, "x"]) == \
        ["every entry of 'l' must be a number"]


# --------------------------------------------------------------------------- validation and normalisation
def test_validation_flags_unknown_file_kinds():
    definition = _definition([{"name": "claim_form", "type": "file", "accept": ["pdf", "exe"]}])
    result = validation.validate_workflow(definition)
    issue = next(i for i in result.issues if i.code == "input.bad_accept")
    assert issue.severity == "error" and "exe" in issue.message
    unread = _definition([{"name": "claim_form", "type": "file"}], steps=[
        WorkflowStep(id="read", type="tool", config={"tool_name": "x", "arguments": {"f": "{{claim_form}}"}})])
    codes = [i.code for i in validation.validate_workflow(unread).issues]
    assert "input.document_no_agent" in codes


def test_the_planners_schema_is_normalised():
    steps = [{"id": "s1", "type": "agent", "config": {"query_template": "{{name}} {{policy_ref}} {{var1}}"}}]
    out = schema.normalise_input_schema(
        [{"name": "name", "type": "TEXT"}, {"name": "name", "type": "int"}, {"name": "bad name"},
         {"name": "doc", "type": "upload", "format": "email", "multiple": True}],
        steps=steps, entry_step="s1", variables={"var1": 1})
    assert [f["name"] for f in out] == ["name", "doc", "policy_ref"]
    assert out[0]["type"] == "string"
    assert out[1]["type"] == "file" and "format" not in out[1] and out[1]["multiple"] == schema.DEFAULT_MULTIPLE_FILES
    assert out[2] == {"name": "policy_ref", "type": "string", "required": True, "description": "Read by the first step."}
    assert schema.normalise_type("Decimal") == "number" and schema.normalise_type(None) == "string"
    assert schema.refs_of("{{{a.b}}} {{ c[0] }} {{a}}") == ["a", "c"]


# --------------------------------------------------------------------------- materialise
def test_materialise_replaces_references_with_the_document_text(monkeypatch):
    client = MagicMock()
    client.libraries.documents.text_content.return_value = {"text": "Claim 42."}
    monkeypatch.setattr(documents, "_client", lambda: client)
    documents._TEXT_CACHE.clear()
    variables = {"claim_form": _ref(), "amount": 3}
    out = documents.materialise(variables)
    assert out["claim_form"] == "[Document: claim.pdf]\nClaim 42."
    assert out["amount"] == 3
    assert schema.is_document_ref(variables["claim_form"])  # the run's own variables keep the reference
    # The text is cached.
    documents.materialise(variables)
    assert client.libraries.documents.text_content.call_count == 1
    documents._TEXT_CACHE.clear()
    plain = {"amount": 3}
    assert documents.materialise(plain) is plain


def test_an_unreadable_document_says_where_to_look(monkeypatch):
    client = MagicMock()
    client.libraries.documents.text_content.side_effect = RuntimeError("down")
    monkeypatch.setattr(documents, "_client", lambda: client)
    documents._TEXT_CACHE.clear()
    out = documents.materialise({"f": [_ref("d9", "a.pdf")]})
    assert out["f"].startswith("[Document: a.pdf]\n[The text of this document could not be read here.")
