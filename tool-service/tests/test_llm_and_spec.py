"""The model client's behaviour (``app.llm.client``, with ``_call`` / ``_client`` monkeypatched) and spec
normalisation (``SynthesisSpec.from_request``), including that every golden eval spec is valid."""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from app.config import settings
from app.llm import client as llm_client
from app.llm import routes
from app.synthesis.profiles import get_profile
from app.synthesis.spec import SynthesisSpec, normalise_input_schema
from tests.samples import gst_spec

GOLDEN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evals", "golden.json")


# --------------------------------------------------------------------------- client
def test_reasoning_chunks_yield_only_the_answer():
    chunks = [{"type": "thinking", "thinking": [{"text": "let me think"}], "text": "hidden"},
              {"type": "text", "text": "def run(**kwargs):"}, SimpleNamespace(type="text", text=" ...")]
    assert llm_client.extract_text(chunks) == "def run(**kwargs): ..."
    assert llm_client.extract_text(None) == "" and llm_client.extract_text("plain") == "plain"
    resp = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[
        SimpleNamespace(text="reasoning…", thought=True), SimpleNamespace(text="answer", thought=False)]))],
        usage_metadata=SimpleNamespace(total_token_count=42))
    assert llm_client._answer(resp) == ("answer", "reasoning…", 42)


@pytest.mark.parametrize("text,expected", [
    ("```python\ndef run(**kwargs):\n    return {}\n```", "def run(**kwargs):\n    return {}"),
    ("Here you go:\n```py\nx = 1\n```\nand\n```\nlonger = 2\n```", "longer = 2\n"),
    ("```\nunterminated = 1", "unterminated = 1"),
    ("no fences at all", "no fences at all"),
])
def test_strip_fences(text, expected):
    assert llm_client.strip_fences(text) == expected


def _scripted(monkeypatch, script):
    """``_call`` answers per model from ``script``: a string, or an exception to raise."""
    calls = []

    def call(route, model, messages, json_mode, effort):
        calls.append((model, effort))
        item = script[model].pop(0)
        if isinstance(item, BaseException):
            raise item
        return item, 5

    monkeypatch.setattr(llm_client, "_call", call)
    monkeypatch.setattr(settings, "TOOL_MODEL_HEDGE_SECONDS", 0)
    return calls


def test_it_falls_back_to_the_second_model(monkeypatch):
    calls = _scripted(monkeypatch, {routes.PRIMARY: [RuntimeError("400 INVALID_ARGUMENT: bad request")],
                                    routes.FALLBACK: ["fallback answer"]})
    assert llm_client.complete("codegen", [{"role": "user", "content": "hi"}]) == ("fallback answer", routes.FALLBACK)
    assert [m for m, _ in calls] == [routes.PRIMARY, routes.FALLBACK]


def test_a_rejected_effort_is_dropped_and_retried(monkeypatch):
    calls = _scripted(monkeypatch, {routes.PRIMARY: [RuntimeError("thinking_level is not supported"), "ok"]})
    assert llm_client.complete("codegen", [{"role": "user", "content": "hi"}]) == ("ok", routes.PRIMARY)
    assert calls == [(routes.PRIMARY, "high"), (routes.PRIMARY, None)]


def test_a_non_retryable_error_becomes_llm_unavailable(monkeypatch):
    _scripted(monkeypatch, {routes.PRIMARY: [PermissionError("403 PERMISSION_DENIED")],
                            routes.FALLBACK: [PermissionError("403 PERMISSION_DENIED")]})
    with pytest.raises(llm_client.LLMUnavailable, match="No model answered for 'codegen'"):
        llm_client.complete("codegen", [{"role": "user", "content": "hi"}])


def test_json_answers_are_parsed_even_with_prose(monkeypatch):
    _scripted(monkeypatch, {routes.PRIMARY: ['Sure: {"cases": [{"input": {"a": 1}}]} done', "not json"],
                            routes.FALLBACK: []})
    assert llm_client.complete_json("testplan", [])[0] == {"cases": [{"input": {"a": 1}}]}
    with pytest.raises(ValueError, match="not valid JSON"):
        llm_client.complete_json("testplan", [])


def test_the_client_is_built_through_the_factory(monkeypatch, _no_real_gemini):
    assert llm_client._client() is _no_real_gemini  # conftest's fake: no test reaches Vertex AI


# --------------------------------------------------------------------------- routes
def test_an_environment_override_applies(monkeypatch):
    monkeypatch.setenv("ROUTE_TESTPLAN_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setenv("ROUTE_TESTPLAN_EFFORT", "omit")
    monkeypatch.setenv("ROUTE_TESTPLAN_TIMEOUT_MS", "30000")
    monkeypatch.setenv("ROUTE_TESTPLAN_FALLBACK", "none")
    route = routes.route_for("testplan")
    assert (route.model, route.reasoning_effort, route.timeout_ms, route.fallback_model) == (
        "gemini-3.5-flash-lite", None, 30000, None)
    with pytest.raises(KeyError):
        routes.route_for("no_such_role")


def test_the_routes_use_only_supported_effort_values():
    for role, route in routes.all_routes().items():
        assert route.reasoning_effort is None or route.reasoning_effort in llm_client.LEVELS, role
        assert route.reasoning_effort is None or route.reasoning_effort in llm_client.BUDGETS, role
    level = llm_client._thinking("gemini-4-argon", "none")
    assert level.thinking_level.name == "LOW"  # a model that always thinks gets LOW, never MINIMAL
    assert llm_client._thinking("gemini-2.5-flash", "high").thinking_budget == llm_client.BUDGETS["high"]
    assert llm_client._thinking(routes.PRIMARY, None) is None


# --------------------------------------------------------------------------- specs
@pytest.mark.parametrize("params,required", [
    ({"type": "object", "properties": {"text": {"type": "str"}}, "required": ["text"]}, None),  # JSON Schema
    ({"properties": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}, None),
    ({"properties": {"text": {"type": "string"}}, "required": ["text"]}, None),  # properties without a type
    ({"text": "The text to count."}, ["text"]),  # name → description
    ({"text": {"type": "text"}, "unknown_required": {"type": "int"}}, ["text", "missing"]),
])
def test_the_parameter_shapes_normalise(params, required):
    schema = normalise_input_schema(params, required)
    assert schema["type"] == "object" and schema["properties"]["text"]["type"] == "string"
    assert schema["required"] == ["text"]


def test_the_kind_is_inferred_from_api_details():
    assert SynthesisSpec.from_request(name="x_tool", description="Adds numbers").kind == "pure"
    assert SynthesisSpec.from_request(name="x_tool", description="Fetch rates",
                                      api_details="GET https://api.example.com/rates").kind == "http"
    assert SynthesisSpec.from_request(name="x_tool", description="Call the weather API",
                                      api_details="No external API. Pure computation over the inputs.").kind == "pure"
    assert SynthesisSpec.from_request(name="x_tool", description="d", kind="http").kind == "http"


def test_the_hash_covers_the_output_contract():
    base = gst_spec()
    other_schema = gst_spec(output_schema={"type": "object", "properties": {"gst_amount": {"type": "number"}}})
    other_example = gst_spec(examples=[{"input": {"subtotal": 100}, "output": {"gst_amount": 18, "grand_total": 118}}])
    assert len({base.content_hash(), other_schema.content_hash(), other_example.content_hash()}) == 3
    assert gst_spec(side_effects="read-only").content_hash() == base.content_hash()  # not part of the contract


def test_activity_rules_are_strict_or_lenient():
    bare = gst_spec(output_schema=None, examples=[{"input": {"subtotal": 1}, "output": {"gst_amount": 0.18,
                                                                                       "grand_total": 1.18}}])
    profile = get_profile("activity")
    issues, _ = profile.validate_spec(bare, strict=True)
    assert any("needs an output_schema" in i for i in issues) and any("at least 2 worked" in i for i in issues)
    issues, warnings = profile.validate_spec(bare, strict=False)
    assert issues == [] and any("needs an output_schema" in w for w in warnings)
    writes = gst_spec(side_effects="write")
    assert any("cannot have 'write' side effects" in i for i in profile.validate_spec(writes, strict=False)[0])


def test_a_bad_name_is_a_spec_issue():
    for name in ("Apply-GST", "ab", "1apply", ""):
        issues, _ = get_profile("activity").validate_spec(gst_spec(name=name))
        assert any("must be snake_case" in i for i in issues), name
    wrong = gst_spec(examples=[{"input": {"subtotal": -5}, "output": {"gst_amount": 0, "grand_total": 0}},
                               {"input": {"subtotal": 1}, "output": {"gst_amount": "x", "grand_total": 1}}])
    issues, _ = get_profile("activity").validate_spec(wrong)
    assert any("example 1 input does not satisfy" in i for i in issues)
    assert any("example 2 output does not satisfy" in i for i in issues)


def test_the_golden_eval_specs_are_valid():
    with open(GOLDEN, encoding="utf-8") as fh:
        golden = json.load(fh)
    assert len(golden) == 16
    purposes = {}
    for raw in golden:
        spec = SynthesisSpec.from_request(**raw)
        issues, _ = get_profile(spec.purpose).validate_spec(spec, strict=True)
        assert issues == [], (spec.name, issues)
        purposes.setdefault((spec.purpose, spec.kind), []).append(spec.name)
    assert len(purposes[("activity", "pure")]) == 10 and len(purposes[("tool", "pure")]) == 4
    assert sorted(purposes[("tool", "http")]) == ["get_current_temperature", "get_exchange_rate"]
    gst = next(SynthesisSpec.from_request(**r) for r in golden if r["name"] == "apply_gst")
    assert gst.content_hash() == gst_spec().content_hash()  # the samples are the golden apply_gst
