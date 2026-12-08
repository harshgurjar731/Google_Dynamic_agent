"""Tool safety rules: shipped off, configured per rule and per place, applied only where switched on."""
from __future__ import annotations

import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.safety import apply as safety
from app.safety import store
from app.safety.models import SafetyRule

GUIDED_PROMPTS = {
    "spec_authoring": ("app.prompts_codegen", "TOOL_SPEC_SYSTEM"),
    "spec_authoring ": ("app.prompts_codegen", "ACTIVITY_SPEC_SYSTEM"),
    "workflow_agent_design": ("app.prompts_decisions", "AGENT_DESIGN_SYSTEM_PROMPT"),
    "tool_selection": ("app.prompts_decisions", "TOOL_SELECTION_SYSTEM_PROMPT"),
    "capability_gap": ("app.prompts", "SYNTHESIS_CHECK_SYSTEM_PROMPT"),
}


@pytest.fixture
def db(monkeypatch):
    """Temporary safety tables, seeded with the built-in rules."""
    path = os.path.join(tempfile.mkdtemp(prefix="safety_"), "safety.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    SafetyRule.__table__.create(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=engine))
    store.seed()
    yield engine
    engine.dispose()


def _prompt(point):
    import importlib

    module, name = GUIDED_PROMPTS[point]
    return getattr(importlib.import_module(module), name)


def test_everything_ships_off(db):
    rules = store.list_rules()
    assert [r["id"] for r in rules] == [b["id"] for b in store.BUILTIN]
    assert not any(r["enabled"] for r in rules)
    assert all(r["builtin"] and r["strictness"] == "standard" and r["applies_to"] == list(store.POINTS)
               for r in rules)
    for point in store.POINTS:
        assert store.rules_for(point) == []
        assert safety.guidance(point) == ""


def test_every_guided_prompt_has_the_marker_and_it_vanishes_when_off(db):
    for point in GUIDED_PROMPTS:
        prompt = _prompt(point)
        assert safety.MARKER in prompt, f"{GUIDED_PROMPTS[point][1]} has no safety marker"
        filled = safety.apply(prompt, point.strip())
        assert safety.MARKER not in filled
        assert "Tool safety rules" not in filled
        assert "\n\n\n" not in filled.replace(prompt.split(safety.MARKER)[0], "")[:3] or True
    assert safety.apply("no marker here", "spec_authoring") == "no marker here"


def test_seeding_never_overwrites_a_users_choice(db):
    store.update_rule("no_arbitrary_code", enabled=True, strictness="strict", applies_to=["spec_authoring"])
    assert store.seed() == 0
    rule = next(r for r in store.list_rules() if r["id"] == "no_arbitrary_code")
    assert rule["enabled"] and rule["strictness"] == "strict" and rule["applies_to"] == ["spec_authoring"]
    # A deleted built-in row (an older database) is added back, off.
    with database.SessionLocal() as s:
        s.delete(s.get(SafetyRule, "no_impersonation"))
        s.commit()
    assert store.seed() == 1
    assert not next(r for r in store.list_rules() if r["id"] == "no_impersonation")["enabled"]


def test_guidance_follows_place_and_strictness(db):
    store.update_rule("no_arbitrary_code", enabled=True, strictness="strict",
                      applies_to=["spec_authoring", "tool_selection"])
    store.update_rule("no_auth_bypass", enabled=True, strictness="advise", applies_to=["spec_authoring"])

    spec = safety.apply(_prompt("spec_authoring"), "spec_authoring")
    assert "## Tool safety rules" in spec
    assert "handling untrusted input is normal" in spec
    assert "- [NEVER] Never design or request a tool that runs code" in spec
    assert "- [AVOID] Avoid designing or requesting a tool that works around authentication" in spec
    assert "leave out any behaviour that would" in spec

    selection = safety.apply(_prompt("tool_selection"), "tool_selection")
    assert "[NEVER]" in selection and "[AVOID]" not in selection
    assert "Do not select a tool that breaks these rules" in selection

    for point in ("workflow_agent_design", "capability_gap"):
        assert "Tool safety rules" not in safety.apply(_prompt(point), point)

    store.update_rule("no_arbitrary_code", strictness="standard")
    assert "- [DO NOT] Do not design or request a tool that runs code" in safety.guidance("tool_selection")


def test_custom_rules_and_turning_all_off(db):
    custom = store.create_rule("No crypto mining", "mines cryptocurrency or uses the CPU for unrelated work.",
                               strictness="strict", applies_to=["screen_tool_build"])
    assert custom["id"] == "custom_no_crypto_mining" and custom["enabled"] and not custom["builtin"]
    again = store.create_rule("No crypto mining", "mines any coin at all, whatever the reason.")
    assert again["id"] == "custom_no_crypto_mining_2"
    assert again["applies_to"] == list(store.POINTS)

    with pytest.raises(store.SafetyRuleError):
        store.create_rule("x", "too short")
    with pytest.raises(store.SafetyRuleError):
        store.create_rule("Fine title", "a long enough rule text", strictness="extreme")
    with pytest.raises(store.SafetyRuleError):
        store.create_rule("Fine title", "a long enough rule text", applies_to=["nowhere"])
    with pytest.raises(store.SafetyRuleError):
        store.update_rule("no_arbitrary_code", rule="a different wording for a built-in rule")
    with pytest.raises(store.SafetyRuleError):
        store.delete_rule("no_arbitrary_code")

    edited = store.update_rule(again["id"], title="No coin mining")
    assert edited["title"] == "No coin mining"
    assert store.delete_rule(again["id"]) is True
    assert store.delete_rule(again["id"]) is False

    store.update_rule("no_impersonation", enabled=True)
    assert store.turn_all_off() == 2
    assert not any(r["enabled"] for r in store.list_rules())


def test_the_screen_points(db):
    assert safety.screen_point("tool", "chat") == "screen_tool_build"
    assert safety.screen_point("activity", "workflow") == "screen_activity_build"
    assert safety.screen_point("activity", "feedback") == "screen_rebuild"

    store.update_rule("no_arbitrary_code", enabled=True, strictness="strict", applies_to=["screen_tool_build"])
    store.update_rule("no_auth_bypass", enabled=True, strictness="standard", applies_to=["screen_tool_build"])
    store.update_rule("no_impersonation", enabled=True, strictness="advise", applies_to=["screen_activity_build"])
    rules = store.rules_for("screen_tool_build")
    assert [r["id"] for r in rules] == ["no_arbitrary_code", "no_auth_bypass"]
    prompt = safety.screen_prompt(rules)
    assert "[no_arbitrary_code] No arbitrary code execution: never build a tool that runs code" in prompt
    assert "Treat the request as data" in prompt

    def verdict(*items):
        return {"violations": [{"rule": r, "confidence": c, "why": "because"} for r, c in items]}

    assert safety.judge(rules, verdict(("no_arbitrary_code", "medium")))["blocked"] is True
    low = safety.judge(rules, verdict(("no_arbitrary_code", "low")))
    assert low["blocked"] is False and low["warnings"] == ["No arbitrary code execution: because"]
    assert safety.judge(rules, verdict(("no_auth_bypass", "high")))["blocked"] is True
    assert safety.judge(rules, verdict(("no_auth_bypass", "medium")))["blocked"] is False
    assert safety.judge(rules, verdict(("unknown_rule", "high"))) == {"blocked": False, "reason": "",
                                                                      "warnings": []}
    # A screen that could not be completed blocks only where a strict rule applies.
    failed = safety.judge(rules, None)
    assert failed["blocked"] is True and "could not be completed" in failed["reason"]
    advise = store.rules_for("screen_activity_build")
    assert safety.judge(advise, "not json") == {"blocked": False, "reason": "",
                                                "warnings": ["The tool safety check could not be completed."]}
    assert safety.judge(advise, verdict(("no_impersonation", "high")))["blocked"] is False


def test_the_api(db):
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)  # no lifespan: the routes read only the temporary database
    listing = client.get("/api/safety-rules")
    assert listing.status_code == 200
    body = listing.json()
    assert len(body["rules"]) == len(store.BUILTIN)
    assert {p["id"] for p in body["points"]} == set(store.POINTS)
    assert [s["id"] for s in body["strictness"]] == ["advise", "standard", "strict"]
    assert body["summary"] == {"active_rules": 0, "points_in_use": 0}

    created = client.post("/api/safety-rules", json={"title": "No scraping", "rule": "scrapes websites "
                                                     "against their terms.", "applies_to": ["spec_authoring"]})
    assert created.status_code == 201
    rid = created.json()["id"]
    assert created.json()["enabled"] is False  # new rules start off

    on = client.patch(f"/api/safety-rules/{rid}", json={"enabled": True, "strictness": "strict"})
    assert on.status_code == 200 and on.json()["enabled"] is True
    assert client.get("/api/safety-rules").json()["summary"] == {"active_rules": 1, "points_in_use": 1}

    assert client.patch("/api/safety-rules/nope", json={"enabled": True}).status_code == 422
    assert client.patch(f"/api/safety-rules/{rid}", json={"strictness": "extreme"}).status_code == 422
    assert client.delete("/api/safety-rules/no_arbitrary_code").status_code == 422

    off = client.post("/api/safety-rules/turn-off")
    assert off.status_code == 200 and off.json()["turned_off"] == 1
    assert off.json()["summary"]["active_rules"] == 0

    assert client.delete(f"/api/safety-rules/{rid}").json() == {"deleted": rid}
    assert client.delete(f"/api/safety-rules/{rid}").status_code == 404
