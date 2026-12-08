"""The versioned registry, the run-time policy per purpose and the legacy-row backfill
(``synthesis.registry``, ``services.execution_service``, ``services.synthesis_service``, ``database``).
``llm_fallback`` is monkeypatched: no test calls a model."""
from __future__ import annotations

import datetime as dt

import pytest

from app import database
from app.config import settings
from app.models import ToolRecord
from app.routes import management
from app.services import execution_service
from app.services.execution_service import execute_tool
from app.services.synthesis_service import import_tool, reject_tool, update_tool
from app.synthesis import registry
from app.synthesis.spec import SynthesisSpec
from tests.samples import BROKEN_IMPORT, GOOD_GST, GOOD_WORD_COUNT, TOOL_SPEC, WRONG_SHAPE_GST, gst_spec


@pytest.fixture
def reg(clean_db, monkeypatch):
    registry.clear_cache()
    fallbacks = []

    def fallback(name, description, args, reason):
        fallbacks.append((name, reason))
        return {"answer": "probably 42", "caveat": "not produced by the tool"}

    monkeypatch.setattr(execution_service, "llm_fallback", fallback)
    yield clean_db, fallbacks
    registry.clear_cache()


def _approved(db, spec, code):
    return registry.create_version(db, spec, code, status="approved", report={"cases": []})


def _run(db, name, **args):
    return execute_tool(db, name, args)


# --------------------------------------------------------------------------- versions
def test_active_and_pinned_versions_resolve_and_rejecting_rolls_back(reg):
    db, _ = reg
    v1 = _approved(db, gst_spec(), GOOD_GST)
    v2 = _approved(db, gst_spec(), GOOD_GST.replace('"source": "computed"', '"source": "computed v2"'))
    assert (v1.version_no, v2.version_no) == (1, 2)
    db.refresh(v1)
    assert v2.is_active and not v1.is_active
    assert registry.resolve(db, "apply_gst").id == v2.id and registry.resolve(db, "apply_gst", 1).id == v1.id
    assert registry.parse_ref("apply_gst@v1") == ("apply_gst", 1) and registry.parse_ref("apply_gst") == ("apply_gst", None)
    assert _run(db, "apply_gst", subtotal=100)["result"]["source"] == "computed v2"
    pinned = _run(db, "apply_gst@1", subtotal=100)
    assert pinned["version"] == 1 and pinned["result"]["source"] == "computed"
    out = reject_tool(db, v2.id)
    assert out["status"] == "rejected" and "version 1 is active again" in out["message"]
    assert registry.resolve(db, "apply_gst").id == v1.id and _run(db, "apply_gst", subtotal=1)["version"] == 1
    assert _run(db, "apply_gst@2", subtotal=1)["reason"] == "not_registered"
    assert _run(db, "no_such_tool")["reason"] == "not_found"


# --------------------------------------------------------------------------- arguments
def test_activity_arguments_are_strict_and_tool_arguments_lenient(reg):
    db, _ = reg
    _approved(db, gst_spec(), GOOD_GST)
    _approved(db, SynthesisSpec.from_request(**TOOL_SPEC), GOOD_WORD_COUNT)
    assert _run(db, "apply_gst", subtotal="1,000")["result"]["data"] == {"gst_amount": 180.0, "grand_total": 1180.0}
    assert _run(db, "apply_gst", subtotal=True)["reason"] == "bad_arguments"  # not a number, even leniently
    assert _run(db, "word_count", text=42)["result"]["data"] == {"words": 1, "characters": 2}  # 42 → "42"


def test_bad_arguments_are_rejected_before_the_code_runs(reg):
    db, _ = reg
    crashing = "def run(**kwargs) -> dict:\n    raise SystemError('must not run')\n"
    _approved(db, gst_spec(), crashing)
    missing = _run(db, "apply_gst")
    assert missing == {"error": "Tool 'apply_gst' requires subtotal, which were not supplied.", "reason": "bad_arguments"}
    invalid = _run(db, "apply_gst", subtotal=-5)
    assert invalid["reason"] == "bad_arguments" and "subtotal" in invalid["error"] and "result" not in invalid


# --------------------------------------------------------------------------- run time
def test_the_output_contract_is_enforced(reg):
    db, _ = reg
    _approved(db, gst_spec(), WRONG_SHAPE_GST)  # stored without verification
    result = _run(db, "apply_gst", subtotal=100)["result"]
    assert result["status"] == "error" and result["error_type"] == "contract_violation"
    assert "'grand_total' is a required property" in result["message"] and result["detail"]["data"]["total"] == 118.0


def test_an_activity_crash_is_an_error_envelope_never_a_fallback(reg, monkeypatch):
    db, fallbacks = reg
    monkeypatch.setattr(settings, "TOOL_RUNTIME_FALLBACK", True)
    _approved(db, gst_spec(), "def run(**kwargs) -> dict:\n    return {'status': 'success', 'data': 1 / 0}\n")
    result = _run(db, "apply_gst", subtotal=1)["result"]
    assert result == {"status": "error", "error_type": "runtime_crash", "message": "ZeroDivisionError: division by zero",
                      "detail": None}
    assert fallbacks == []


def test_the_tool_fallback_is_opt_in_and_labelled(reg, monkeypatch):
    db, fallbacks = reg
    failing = ("def run(**kwargs) -> dict:\n    return {'status': 'error', 'error_type': 'network_error', "
               "'message': 'upstream down'}\n")
    _approved(db, SynthesisSpec.from_request(**TOOL_SPEC), failing)
    monkeypatch.setattr(settings, "TOOL_RUNTIME_FALLBACK", False)
    assert _run(db, "word_count", text="hi")["result"]["message"] == "upstream down" and fallbacks == []
    monkeypatch.setattr(settings, "TOOL_RUNTIME_FALLBACK", True)
    result = _run(db, "word_count", text="hi")["result"]
    assert result["status"] == "degraded" and result["source"] == "llm_fallback"
    assert "written by a language model and is not verified" in result["message"]
    assert result["original_error"]["message"] == "upstream down" and fallbacks == [("word_count", "upstream down")]


# --------------------------------------------------------------------------- edits and imports
def test_an_edit_is_verified_and_becomes_a_new_version(reg):
    db, _ = reg
    v1 = _approved(db, gst_spec(), GOOD_GST)
    edited = update_tool(db, v1.id, GOOD_GST.replace('"source": "computed"', '"source": "hand edit"'))
    assert edited["status"] == "approved" and edited["version"] == 2
    assert _run(db, "apply_gst", subtotal=100)["result"]["source"] == "hand edit"
    broken = update_tool(db, v1.id, WRONG_SHAPE_GST)
    assert broken["status"] == "error" and "failed verification at 'output_schema'" in broken["message"]
    assert update_tool(db, v1.id, v1.source_code)["status"] == "unchanged"


def test_a_failed_import_check_blocks_registration(reg):
    db, _ = reg
    with pytest.raises(registry.RegistrationError, match="failed to import in the sandbox"):
        _approved(db, gst_spec(), BROKEN_IMPORT)
    assert registry.versions_of(db, "apply_gst") == []
    out = import_tool(db, "apply_gst", gst_spec().tool_schema(), BROKEN_IMPORT)
    assert out["status"] == "error" and out["message"].startswith("Could not install")


def test_an_import_keeps_the_pinned_version_number_when_it_is_free(reg):
    db, _ = reg
    schema = gst_spec().tool_schema()
    first = import_tool(db, "apply_gst", schema, GOOD_GST, row_hash="h-1", version_no=4, purpose="activity")
    assert first["status"] == "imported" and first["version"] == 4
    assert import_tool(db, "apply_gst", schema, GOOD_GST, row_hash="h-1")["status"] == "exists"
    taken = import_tool(db, "apply_gst", schema, GOOD_GST + "\n# copy\n", row_hash="h-2", version_no=4)
    assert taken["version"] == 5  # 4 is taken: the next number
    assert _run(db, "apply_gst", subtotal=100)["version"] == 5


# --------------------------------------------------------------------------- backfill
def test_the_backfill_numbers_legacy_rows_and_activates_the_newest(reg):
    db, _ = reg
    t0 = dt.datetime(2025, 1, 1, tzinfo=dt.timezone.utc)
    for i, status in enumerate(("approved", "approved", "pending_approval")):
        db.add(ToolRecord(name="legacy_tool", hash=f"legacy-{i}", schema_json="{}", source_code="x = 1",
                          status=status, version_no=1, is_active=False, created_at=t0 + dt.timedelta(days=i)))
    db.commit()
    database._backfill_versions()
    db.expire_all()
    rows = sorted(registry.versions_of(db, "legacy_tool"), key=lambda r: r.version_no)
    assert [(r.hash, r.version_no, bool(r.is_active)) for r in rows] == [
        ("legacy-0", 1, False), ("legacy-1", 2, True), ("legacy-2", 3, False)]
    database._backfill_versions()  # idempotent
    db.expire_all()
    assert [r.version_no for r in sorted(registry.versions_of(db, "legacy_tool"), key=lambda r: r.id)] == [1, 2, 3]


# --------------------------------------------------------------------------- secrets
SECRET_CODE = ("def run(**kwargs) -> dict:\n    token = (kwargs.get('_secrets') or {}).get('API_TOKEN', '')\n"
               "    return {'status': 'success', 'data': {'token_tail': token[-4:]}}\n")


def test_vault_callers_are_asked_for_secrets_and_their_values_win(reg, monkeypatch):
    db, _ = reg
    spec = SynthesisSpec.from_request(**{**TOOL_SPEC, "secrets": ["API_TOKEN"], "output_schema": None})
    _approved(db, spec, SECRET_CODE)
    monkeypatch.setattr(settings, "SECRETS_ALLOWLIST", "API_TOKEN")
    monkeypatch.delenv("API_TOKEN", raising=False)
    asked = execute_tool(db, "word_count", {"text": "x"}, vault=True)  # no value anywhere: ask the caller
    assert asked["reason"] == "secrets_required" and asked["secrets"] == ["API_TOKEN"]
    looked_up = execute_tool(db, "word_count", {"text": "x"}, secret_names=["API_TOKEN"], vault=True)
    assert looked_up["result"]["data"] == {"token_tail": ""}  # the vault had none: not asked again
    monkeypatch.setenv("API_TOKEN", "env-value-ENV1")
    from_vault = execute_tool(db, "word_count", {"text": "x"}, secrets={"API_TOKEN": "vault-value-VLT9"}, vault=True)
    assert from_vault["result"]["data"] == {"token_tail": "VLT9"}
    from_env = execute_tool(db, "word_count", {"text": "x"})
    assert from_env["result"]["data"] == {"token_tail": "ENV1"}
    monkeypatch.setattr(settings, "SECRETS_ALLOWLIST", "")
    assert execute_tool(db, "word_count", {"text": "x"})["result"]["data"] == {"token_tail": ""}  # not allow-listed


def test_listings_carry_the_secret_names_but_not_the_spec(reg):
    db, _ = reg
    spec = SynthesisSpec.from_request(**{**TOOL_SPEC, "secrets": ["API_TOKEN"]})
    record = _approved(db, spec, GOOD_WORD_COUNT)
    [listed] = management.list_tools(include_versions=False, db=db).tools
    assert listed.secrets == ["API_TOKEN"] and listed.spec is None and listed.report is None
    full = management.get_tool(record.id, db=db)
    assert full.spec["secrets"] == ["API_TOKEN"] and full.secrets == ["API_TOKEN"]
