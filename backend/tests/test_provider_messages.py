"""Message, tool, schema and response conversion between chat payloads and Gemini
(``providers/google/messages.py``), plus the OCR markdown builders. Pure tests: no
network. Gemini responses are built with ``google.genai.types`` constructors so
attribute access matches production."""
from __future__ import annotations

import json

from google.genai import types

from app.providers.google import messages as conv
from app.providers.google import ocr


def _call(cid, name, args="{}"):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": args}}


# --------------------------------------------------------------------------- to_gemini
def test_roles_and_system_merge():
    system, contents = conv.to_gemini([
        {"role": "system", "content": "Be brief."},
        {"role": "system", "content": "Answer in English."},
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello"},
    ])
    assert system == "Be brief.\n\nAnswer in English."
    assert [c.role for c in contents] == ["user", "model"]
    assert contents[0].parts[0].text == "Hi"


def test_tool_call_and_result_pairing_grouped_in_one_turn():
    _, contents = conv.to_gemini([
        {"role": "user", "content": "weather in two cities"},
        {"role": "assistant", "content": "", "tool_calls": [_call("c1", "weather", '{"city": "Oslo"}'), _call("c2", "weather", '{"city": "Rome"}')]},
        {"role": "tool", "tool_call_id": "c2", "name": "weather", "content": '{"t": 20}'},
        {"role": "tool", "tool_call_id": "c1", "name": "weather", "content": '{"t": 5}'},
    ])
    model_turn, responses = contents[1], contents[2]
    assert model_turn.role == "model"
    assert [p.function_call.id for p in model_turn.parts] == ["c1", "c2"]
    assert model_turn.parts[0].function_call.args == {"city": "Oslo"}
    assert responses.role == "user"
    # responses follow the call order, paired by id
    assert [p.function_response.id for p in responses.parts] == ["c1", "c2"]
    assert responses.parts[0].function_response.response == {"content": {"t": 5}}


def test_missing_tool_result_gets_a_synthetic_response():
    _, contents = conv.to_gemini([
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "", "tool_calls": [_call("c1", "a"), _call("c2", "b")]},
        {"role": "tool", "tool_call_id": "c1", "name": "a", "content": "done"},
        {"role": "user", "content": "next"},
    ])
    responses = contents[2]
    assert len(responses.parts) == 2
    assert responses.parts[1].function_response.name == "b"
    assert responses.parts[1].function_response.response == conv.NO_RESULT


def test_thought_signature_fallback_is_sent_with_calls():
    _, contents = conv.to_gemini([
        {"role": "user", "content": "x"},
        {"role": "assistant", "content": "", "tool_calls": [_call("never-seen", "f")]},
        {"role": "tool", "tool_call_id": "never-seen", "content": "{}"},
    ])
    assert contents[1].parts[0].thought_signature == conv.signature_for("never-seen")


def test_empty_messages_are_dropped_and_chunks_converted():
    _, contents = conv.to_gemini([
        {"role": "user", "content": ""},
        {"role": "user", "content": [{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]},
    ])
    assert len(contents) == 1
    parts = contents[0].parts
    assert parts[0].text == "look"
    assert parts[1].inline_data.mime_type == "image/png"


# --------------------------------------------------------------------------- schemas
def test_schema_ref_inlining_nullable_and_removed_keys():
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Order",
        "type": "object",
        "additionalProperties": False,
        "$defs": {"Item": {"type": "object", "properties": {"sku": {"type": "string"}}, "required": ["sku"]}},
        "properties": {
            "item": {"$ref": "#/$defs/Item"},
            "note": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
            "kind": {"const": "order"},
            "count": {"type": ["integer", "null"]},
        },
        "required": ["item", "missing"],
    }
    out = conv.schema_for_gemini(schema)
    assert "additionalProperties" not in out and "$defs" not in out and "title" not in out
    assert out["properties"]["item"]["properties"]["sku"]["type"] == "string"
    assert out["properties"]["note"] == {"type": "string", "nullable": True}
    assert out["properties"]["kind"]["enum"] == ["order"]
    assert out["properties"]["count"] == {"type": "integer", "nullable": True}
    assert out["required"] == ["item"]
    # accepted by the SDK's typed Schema (extra=forbid)
    assert conv.to_schema(schema).properties["item"].required == ["sku"]


def test_tools_to_gemini_skips_builtins():
    tools = conv.tools_to_gemini([
        {"type": "function", "function": {"name": "lookup", "description": "Find", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}},
        {"type": "web_search"},
    ])
    assert len(tools) == 1
    assert [d.name for d in tools[0].function_declarations] == ["lookup"]


# --------------------------------------------------------------------------- responses
def _response(parts, finish="STOP", usage=None):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=parts), finish_reason=finish)],
        usage_metadata=usage or types.GenerateContentResponseUsageMetadata(prompt_token_count=10, candidates_token_count=5, thoughts_token_count=3, total_token_count=18),
    )


def test_finish_reason_mapping():
    assert conv.map_finish_reason("STOP", False) == "stop"
    assert conv.map_finish_reason("STOP", True) == "tool_calls"
    assert conv.map_finish_reason("MAX_TOKENS", False) == "length"
    assert conv.map_finish_reason("SAFETY", False) == "error"
    assert conv.map_finish_reason("MALFORMED_FUNCTION_CALL", False) == "malformed_function_call"


def test_usage_counts_thinking_tokens_as_completion():
    res = conv.from_gemini(_response([types.Part(text="ok")]), "gemini-3.8-flash")
    assert (res.usage.prompt_tokens, res.usage.completion_tokens, res.usage.total_tokens) == (10, 8, 18)


def test_thought_parts_become_a_thinking_chunk_list():
    parts = [types.Part(text="let me think", thought=True), types.Part(text="42")]
    plain = conv.from_gemini(_response(parts), "m")
    assert plain.content == "42" and plain.thinking == "let me think"
    rich = conv.from_gemini(_response(parts), "m", want_thinking=True)
    assert rich.content[0]["type"] == "thinking"
    assert rich.content[1] == {"type": "text", "text": "42"}


def test_function_calls_keep_ids_and_signatures():
    part = types.Part(function_call=types.FunctionCall(id="call_9", name="lookup", args={"q": "x"}), thought_signature=b"sig-bytes")
    res = conv.from_gemini(_response([part]), "m")
    assert res.finish_reason == "tool_calls"
    assert res.tool_calls[0].id == "call_9"
    assert json.loads(res.tool_calls[0].arguments) == {"q": "x"}
    assert conv.signature_for("call_9") == b"sig-bytes"


def test_missing_call_id_is_generated():
    part = types.Part(function_call=types.FunctionCall(name="lookup", args={}))
    res = conv.from_gemini(_response([part]), "m")
    assert res.tool_calls[0].id


# --------------------------------------------------------------------------- OCR
def test_layout_fixture_to_markdown_with_headings_lists_and_tables():
    from google.cloud import documentai_v1 as documentai

    D = documentai.Document.DocumentLayout.DocumentLayoutBlock
    blocks = [
        D(block_id="1", page_span=D.LayoutPageSpan(page_start=1, page_end=1), text_block=D.LayoutTextBlock(text="Report", type_="heading-1")),
        D(block_id="2", page_span=D.LayoutPageSpan(page_start=1, page_end=1), text_block=D.LayoutTextBlock(text="Intro text.", type_="paragraph")),
        D(block_id="3", page_span=D.LayoutPageSpan(page_start=2, page_end=2), table_block=D.LayoutTableBlock(
            header_rows=[D.LayoutTableRow(cells=[D.LayoutTableCell(blocks=[D(text_block=D.LayoutTextBlock(text="A"))]), D.LayoutTableCell(blocks=[D(text_block=D.LayoutTextBlock(text="B"))])])],
            body_rows=[D.LayoutTableRow(cells=[D.LayoutTableCell(blocks=[D(text_block=D.LayoutTextBlock(text="1"))]), D.LayoutTableCell(blocks=[D(text_block=D.LayoutTextBlock(text="2"))])])],
        )),
    ]
    doc = documentai.Document(document_layout=documentai.Document.DocumentLayout(blocks=blocks))
    pages = ocr.layout_to_pages(doc)
    assert len(pages) == 2
    assert pages[0]["markdown"].startswith("# Report")
    assert "Intro text." in pages[0]["markdown"]
    assert "| A | B |" in pages[1]["markdown"] and "| 1 | 2 |" in pages[1]["markdown"]


def test_page_markers_round_trip():
    md = "<!-- page 1 -->\nfirst\n<!-- page 2 -->\nsecond"
    pages = ocr.split_pages(md)
    assert [p["markdown"].strip() for p in pages] == ["first", "second"]
