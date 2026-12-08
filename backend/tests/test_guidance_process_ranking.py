"""Guidance picked together with process knowledge: ranking, per-stage views, view places and facts
(knowledge_context_layer.resolve_guidance and knowledge.retrieval). No model or database calls."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.config import settings
from app.knowledge import embed, retrieval
from app.knowledge import store as kstore
from app.layers import knowledge_context_layer as kcl
from app.process import context as pcontext

PROCESS = {
    "process": {"name": "Invoice approval"},
    "objective": "Pay supplier invoices correctly",
    "triggers": [{"id": "t1", "description": "A supplier invoice arrives"}],
    "stages": [
        {"id": "capture", "name": "Capture", "purpose": "Read the invoice", "outputs": ["invoice"]},
        {"id": "match", "name": "Three-way match", "purpose": "Compare invoice with purchase order",
         "controls": ["c_match"]},
        {"id": "pay", "name": "Payment", "purpose": "Release the payment"},
    ],
    "controls": [{"id": "c_match", "description": "Tolerance check on price variance"},
                 {"id": "c_dual", "description": "Dual approval above the limit", "applies_to": ["pay"]}],
    "risks": [{"id": "r_dup", "description": "Duplicate payment to a supplier", "applies_to": ["pay"]}],
    "regulations": [{"id": "sox", "name": "Sarbanes-Oxley"}],
    "data_entities": [{"id": "invoice", "name": "invoice", "classification": "confidential",
                       "produced_by": ["capture"]}],
    "execution_profile": {"task_horizon": "multi_step", "interaction_mode": "autonomous"},
}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def process():
    return pcontext.build([{"id": 1, "title": "Invoice approval", "version": 2, "content": PROCESS}], "inventory")


def _item(i, title, body, layers=("design",), **extra):
    return {"id": i, "title": title, "body": body, "strength": "should", "layers": list(layers), "tags": [], **extra}


ITEMS = [
    _item(1, "Name steps clearly", "Workflow steps named clearly"),
    _item(2, "Greet warmly", "Open with a friendly greeting"),
    _item(3, "Variance tolerance", "Add a tolerance check on price variance"),
    _item(4, "Duplicate payment", "Look for a duplicate payment before release"),
]
GOAL = "Build a workflow whose steps are named clearly"


def _ids(rows):
    return [r["id"] for r in rows]


# --------------------------------------------------------------------------- process text
def test_the_query_text_carries_the_process_in_plain_words(process):
    text = pcontext.query_text(process)
    for words in ("Invoice approval", "Pay supplier invoices correctly", "A supplier invoice arrives",
                  "Three-way match: Compare invoice with purchase order", "Tolerance check on price variance",
                  "Duplicate payment to a supplier", "Sarbanes-Oxley"):
        assert words in text
    assert pcontext.query_text({"enabled": False}) == ""


def test_each_stage_text_holds_only_its_own_controls_and_data(process):
    texts = pcontext.stage_texts(process)
    assert set(texts) == {"stage:capture", "stage:match", "stage:pay"}
    assert "Tolerance check" in texts["stage:match"] and "Dual approval" not in texts["stage:match"]
    assert "Dual approval" in texts["stage:pay"] and "Duplicate payment" in texts["stage:pay"]
    assert "Tolerance" not in texts["stage:pay"]
    assert "invoice (confidential)" in texts["stage:capture"]


def test_requirement_facts_come_from_the_process(monkeypatch):
    assert kcl.derived_requirements(PROCESS) == {"complexity": "complex"}
    assert kcl.derived_requirements({"execution_profile": {"task_horizon": "single_step",
                                                           "interaction_mode": "user_dialogue"}}) == {
        "complexity": "simple", "task_type": "conversation"}
    assert kcl.derived_requirements({"execution_profile": {"task_horizon": "few_steps"}}) == {"complexity": "moderate"}
    assert kcl.derived_requirements("not a document") == {}
    monkeypatch.setattr(settings, "GUIDANCE_PROCESS_REQUIREMENTS", False, raising=False)
    assert kcl.derived_requirements(PROCESS) == {}


# --------------------------------------------------------------------------- ranking
def test_the_process_surfaces_guidance_the_goal_never_mentions(process):
    plain = retrieval.select(GOAL, items=ITEMS, limit=2)
    assert _ids(plain) == [1, 2]
    ranked = retrieval.select(GOAL, items=ITEMS, limit=2, process_text=pcontext.query_text(process))
    assert ranked[0]["id"] == 1  # the goal still leads
    assert ranked[1]["id"] in (3, 4)


def test_without_a_process_the_ranking_is_unchanged():
    plain = retrieval.select(GOAL, items=ITEMS)
    same = retrieval.select(GOAL, items=ITEMS, process_text="", process_vector=None)
    assert [(r["id"], r["score"]) for r in plain] == [(r["id"], r["score"]) for r in same]


def test_the_process_vector_adds_meaning_but_ranks_below_the_goal():
    items = [_item(10, "Alpha", "aaa", embedding=[1.0, 0.0, 0.0]), _item(11, "Beta", "bbb", embedding=[0.0, 1.0, 0.0]),
             _item(12, "Gamma", "ccc", embedding=[0.0, 0.0, 1.0])]
    rows = retrieval.select("zzz", items=items, query_vector=[1.0, 0.0, 0.0], process_vector=[0.0, 1.0, 0.0])
    assert _ids(rows) == [10, 11, 12]
    scores = {r["id"]: r["score"] for r in rows}
    assert scores[10] - scores[12] == pytest.approx(retrieval.weight("GOAL"))
    assert scores[11] - scores[12] == pytest.approx(retrieval.weight("PROCESS"))
    assert retrieval.weight("GOAL") > retrieval.weight("PROCESS")
    assert all("embedding" not in r for r in rows)


# --------------------------------------------------------------------------- views
def test_every_view_keeps_some_places():
    items = [_item(20, "Design one", "design design", layers=("design",), strength="must"),
             _item(21, "Design two", "design", layers=("design",), strength="must"),
             _item(22, "Code only", "code", layers=("code",), strength="may")]
    assert _ids(retrieval.select("design", items=items, limit=2)) == [20, 21]
    assert _ids(retrieval.select("design", items=items, limit=2, view_min=1)) == [20, 21, 22]


def test_view_places_follow_the_setting(monkeypatch):
    assert kcl.view_min() == 3
    monkeypatch.setattr(settings, "GUIDANCE_VIEW_MIN", 10, raising=False)
    assert kcl.view_min() == 6  # never more than a view shows
    monkeypatch.setattr(settings, "GUIDANCE_VIEW_MIN", 0, raising=False)
    assert kcl.view_min() == 0


def _pack(process, items):
    stages = [{"key": k, "text": t} for k, t in pcontext.stage_texts(process).items()]
    return retrieval.build_pack(items, stages=stages)


def _rendered_ids(text):
    return [int(line.split("[guidance:", 1)[1].split("]", 1)[0]) for line in text.splitlines() if "[guidance:" in line]


def test_a_stage_gets_the_guidance_for_its_own_work(process):
    items = [dict(ITEMS[3], score=5.0), dict(ITEMS[2], score=4.0)]  # run order: duplicate payment, then tolerance
    pack = _pack(process, items)
    assert _rendered_ids(retrieval.render(pack, "design", focus="match")) == [3, 4]
    assert _rendered_ids(retrieval.render(pack, "design", focus="stage:pay")) == [4, 3]


def test_no_focus_or_an_unknown_stage_keeps_the_run_order(process):
    items = [dict(ITEMS[2], score=5.0), dict(ITEMS[3], score=4.0)]
    pack = _pack(process, items)
    assert _rendered_ids(retrieval.render(pack, "design")) == [3, 4]
    assert _rendered_ids(retrieval.render(pack, "design", focus="nowhere")) == [3, 4]
    assert retrieval.render(pack, "code") == ""


def test_stage_vectors_re_rank_by_meaning():
    items = [{"id": 30, "title": "x", "body": "", "score": 2.0, "embedding": [1.0, 0.0]},
             {"id": 31, "title": "y", "body": "", "score": 1.0, "embedding": [0.0, 1.0]}]
    ranked = retrieval.rank_for_stage(items, {"text": "", "vector": [0.0, 1.0]})
    assert _ids(ranked) == [31, 30]
    assert ranked[0]["score"] == pytest.approx(1.0 + retrieval.weight("STAGE"))
    assert retrieval.rank_for_stage(items, None) is items


# --------------------------------------------------------------------------- the resolver
class _EmbedClient:
    """Embeds by keyword: greet → w, payment/duplicate → y, tolerance/variance → z, anything else → x."""

    def __init__(self):
        self.calls = []
        self.embeddings = SimpleNamespace(create=self.create)

    @staticmethod
    def vector(text):
        low = text.lower()
        if "greet" in low:
            return [0.0, 0.0, 0.0, 1.0]
        if "duplicate" in low or "payment" in low:
            return [0.0, 1.0, 0.0, 0.0]
        if "tolerance" in low or "variance" in low:
            return [0.0, 0.0, 1.0, 0.0]
        return [1.0, 0.0, 0.0, 0.0]

    def create(self, model, inputs, task):
        self.calls.append((task, list(inputs)))
        return {"data": [{"embedding": self.vector(t)} for t in inputs]}


@pytest.fixture
def stored(monkeypatch):
    embed._CACHE.clear()
    items = [dict(i, embedding=_EmbedClient.vector(f"{i['title']} {i['body']}")) for i in ITEMS]
    monkeypatch.setattr(kstore, "has_active_guidance", lambda: True)
    monkeypatch.setattr(kstore, "list_items", lambda **kw: [dict(i) for i in items])
    return items


def _ctx(client):
    return SimpleNamespace(client=client, metadata={}, guidance_request={"mode": "auto"})


def test_the_resolver_ranks_with_the_process_and_keeps_the_stage_texts(stored, process):
    from app.knowledge import pipeline as kp

    client = _EmbedClient()
    ctx = _ctx(client)
    pack = run(kcl.resolve_guidance(ctx, GOAL, [], {}, "both", process))
    assert ctx.metadata[kp.CONTEXT_KEY] is pack and ctx.metadata[kp.USAGE_KEY] == {}
    assert [c[0] for c in client.calls] == ["RETRIEVAL_QUERY", "RETRIEVAL_DOCUMENT"]
    assert len(client.calls[1][1]) == 1 + 3  # the process text and one text per stage
    assert [s["key"] for s in pack["stages"]] == ["stage:capture", "stage:match", "stage:pay"]
    assert all(s["text"] and s["vector"] for s in pack["stages"])
    order = _ids(pack["items"])
    assert order[0] == 1 and order.index(2) == 3  # process guidance outranks the unrelated item
    assert _rendered_ids(retrieval.render(pack, "design", focus="pay"))[0] == 4
    assert _rendered_ids(retrieval.render(pack, "design", focus="match"))[0] == 3


def test_without_a_process_no_extra_embedding_call(stored):
    client = _EmbedClient()
    pack = run(kcl.resolve_guidance(_ctx(client), GOAL + " again", [], {}, "both", None))
    assert [c[0] for c in client.calls] == ["RETRIEVAL_QUERY"]
    assert pack["stages"] == [] and _ids(pack["items"])[0] == 1


def test_the_switches_turn_process_and_stage_ranking_off(stored, process, monkeypatch):
    monkeypatch.setattr(settings, "GUIDANCE_PROCESS_RANKING", False, raising=False)
    monkeypatch.setattr(settings, "GUIDANCE_STAGE_RANKING", False, raising=False)
    client = _EmbedClient()
    pack = run(kcl.resolve_guidance(_ctx(client), GOAL + " switched off", [], {}, "both", process))
    assert [c[0] for c in client.calls] == ["RETRIEVAL_QUERY"] and pack["stages"] == []

    monkeypatch.setattr(settings, "GUIDANCE_STAGE_RANKING", True, raising=False)
    client = _EmbedClient()
    pack = run(kcl.resolve_guidance(_ctx(client), GOAL + " stages only", [], {}, "both", process))
    assert len(client.calls[1][1]) == 3 and len(pack["stages"]) == 3


def test_guidance_off_or_nothing_selected_resolves_nothing(stored, process):
    ctx = SimpleNamespace(client=None, metadata={}, guidance_request={"mode": "off"})
    assert run(kcl.resolve_guidance(ctx, GOAL, [], {}, "both", process)) is None
    ctx.guidance_request = {"mode": "selected", "item_ids": []}
    assert run(kcl.resolve_guidance(ctx, GOAL, [], {}, "both", process)) is None


# --------------------------------------------------------------------------- conditions
def test_workflow_conditions_on_complexity_are_checked_with_process_facts():
    facts = retrieval.facts_from(PROCESS, kcl.derived_requirements(PROCESS))
    complex_only = [{"attribute": "requirements.complexity", "op": "eq", "value": "complex"}]
    simple_only = [{"attribute": "requirements.complexity", "op": "eq", "value": "simple"}]
    assert retrieval.evaluate(complex_only, facts) == "true"
    assert retrieval.evaluate(simple_only, facts) == "false"
    assert retrieval.evaluate(complex_only, retrieval.facts_from(PROCESS)) == "unknown"
    items = [_item(40, "Complex", "x", conditions=complex_only), _item(41, "Simple", "x", conditions=simple_only)]
    rows = retrieval.select("x", items=items, facts=facts)
    assert _ids(rows) == [40] and rows[0]["applies"] == "true"
