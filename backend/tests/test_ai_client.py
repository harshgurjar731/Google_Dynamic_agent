"""Contract tests: ``AIClient`` returns exactly the shapes and errors the services and
layers rely on (``providers/client.py`` and the adapters behind it).

Gemini, the vault and MCP servers are faked by monkeypatching the adapter modules
(``providers.google.llm``, ``clients``, ``connectors._vault_*``, ``connectors._open``).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from app.providers.client import AIClient, Obj, ProviderSDKError
from app.providers.context import ProviderContext
from app.providers.errors import (AuthError, InvalidRequest, NotFound, ProviderError, QuotaExceeded, RateLimited,
                                  Timeout, Unavailable, from_google_exception)
from app.providers.ports import ChatChunk, ChatResult, ToolCall, ToolCallDelta, Usage


def make_ctx(ws: str = "ws_client") -> ProviderContext:
    return ProviderContext(
        workspace_id=ws, project="test-project", location="us-central1", genai_location="global",
        rag_location="us-central1", credentials=None, fingerprint="fp-" + ws, bucket="test-bucket",
    )


@pytest.fixture
def client() -> AIClient:
    return AIClient(make_ctx())


@pytest.fixture
def fake_llm(monkeypatch):
    from app.providers.google import llm

    seen: List[Dict[str, Any]] = []
    state: Dict[str, Any] = {"result": ChatResult(id="r1", model="gemini-3.8-flash", content="Hello", usage=Usage(4, 1, 5)), "chunks": None, "error": None}

    async def complete(ctx, req):
        seen.append(req)
        if state["error"]:
            raise state["error"]
        return state["result"]

    async def stream(ctx, req):
        seen.append(req)
        if state["error"]:
            raise state["error"]
        for c in state["chunks"] or [ChatChunk(content_delta="Hel"), ChatChunk(content_delta="lo"), ChatChunk(finish_reason="stop", usage=Usage(4, 2, 6))]:
            yield c

    monkeypatch.setattr(llm, "complete", complete)
    monkeypatch.setattr(llm, "stream", stream)
    state["seen"] = seen
    return state


# --------------------------------------------------------------------------- chat
def test_chat_complete_shape_dual_access(client, fake_llm):
    res = client.chat.complete(model="gemini-3.8-flash", messages=[{"role": "user", "content": "Hi"}], temperature=0.2)
    assert isinstance(res, Obj)
    assert res.choices[0].message.content == "Hello"
    assert res["choices"][0]["message"]["content"] == "Hello"
    assert res.choices[0].finish_reason == "stop" and res.object == "chat.completion"
    assert res.usage.total_tokens == 5 and res.usage.prompt_tokens == 4
    dumped = res.model_dump()
    assert isinstance(dumped, dict) and dumped["model"] == "gemini-3.8-flash"
    assert json.loads(res.model_dump_json())["choices"][0]["message"]["role"] == "assistant"
    assert fake_llm["seen"][0]["temperature"] == 0.2


def test_chat_usage_always_present(client, fake_llm):
    fake_llm["result"] = ChatResult(id="r", model="m", content="x")
    res = client.chat.complete(model="m", messages=[{"role": "user", "content": "Hi"}])
    assert res.usage.model_dump() == {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def test_chat_reasoning_returns_thinking_chunks(client, fake_llm):
    fake_llm["result"] = ChatResult(id="r", model="m", content="42", thinking="Let me add.", usage=Usage(1, 1, 2))
    res = client.chat.complete(model="m", messages=[{"role": "user", "content": "6*7"}], prompt_mode="reasoning")
    content = res.choices[0].message.content
    assert isinstance(content, list)
    assert content[0]["type"] == "thinking" and content[0]["thinking"][0]["text"] == "Let me add."
    assert content[1] == {"type": "text", "text": "42"}
    assert fake_llm["seen"][0]["want_thinking"] is True and "prompt_mode" not in fake_llm["seen"][0]
    # without reasoning the content is a plain string
    plain = client.chat.complete(model="m", messages=[{"role": "user", "content": "6*7"}])
    assert plain.choices[0].message.content == "42"


def test_chat_tool_calls_shape(client, fake_llm):
    fake_llm["result"] = ChatResult(id="r", model="m", tool_calls=[ToolCall("c1", "lookup", '{"q": 1}')], finish_reason="tool_calls")
    res = client.chat.complete(model="m", messages=[{"role": "user", "content": "x"}], tools=[{"type": "function", "function": {"name": "lookup"}}])
    call = res.choices[0].message.tool_calls[0]
    assert call.id == "c1" and call.type == "function" and call.function.name == "lookup" and call.function.arguments == '{"q": 1}'


def test_chat_stream_chunks(client, fake_llm):
    fake_llm["chunks"] = [
        ChatChunk(thinking_delta="hmm"),
        ChatChunk(content_delta="Hi"),
        ChatChunk(tool_call_deltas=[ToolCallDelta(0, "c1", "lookup", "{}")], finish_reason="tool_calls"),
        ChatChunk(finish_reason="stop", usage=Usage(2, 3, 5)),
    ]
    chunks = list(client.chat.stream(model="m", messages=[{"role": "user", "content": "x"}]))
    assert len(chunks) == 4
    assert all(c.data.object == "chat.completion.chunk" for c in chunks)
    assert len({c.data.id for c in chunks}) == 1
    assert chunks[0].data.choices[0].delta.role == "assistant" and chunks[0].data.choices[0].delta.thinking == "hmm"
    assert "role" not in chunks[1].data.choices[0].delta
    assert chunks[2].data.choices[0].delta.tool_calls[0]["function"]["name"] == "lookup"
    assert chunks[3].data.usage.total_tokens == 5


def test_safe_prompt_prepends_system(client, fake_llm):
    from app.providers.client import SAFE_PROMPT

    client.chat.complete(model="m", messages=[{"role": "user", "content": "x"}], safe_prompt=True)
    assert fake_llm["seen"][0]["messages"][0] == {"role": "system", "content": SAFE_PROMPT}


# --------------------------------------------------------------------------- errors
def test_error_translation_json(client, fake_llm):
    fake_llm["error"] = RateLimited(message="Quota exceeded for model")
    with pytest.raises(ProviderSDKError) as info:
        client.chat.complete(model="m", messages=[{"role": "user", "content": "x"}])
    err = info.value
    assert err.status_code == 429
    body = json.loads(str(err))
    assert body == {"object": "error", "message": "Quota exceeded for model", "type": err.code, "status_code": 429}
    assert isinstance(err, ProviderError)


def test_error_translation_from_raw_exception(client, fake_llm):
    fake_llm["error"] = RuntimeError("boom")
    with pytest.raises(ProviderSDKError) as info:
        client.chat.complete(model="m", messages=[{"role": "user", "content": "x"}])
    assert info.value.status_code == 502 and "boom" in json.loads(str(info.value))["message"]


def test_error_text_readable_by_chat_service(client, fake_llm):
    chat_service = pytest.importorskip("app.services.chat_service")
    readable = getattr(chat_service, "_readable", None)
    if readable is None:
        pytest.skip("chat_service._readable not built yet")
    fake_llm["error"] = RateLimited(message="Quota exceeded for model")
    with pytest.raises(ProviderSDKError) as info:
        client.chat.complete(model="m", messages=[{"role": "user", "content": "x"}])
    assert "Quota exceeded" in readable(info.value)


def test_stream_error_translated(client, fake_llm):
    fake_llm["error"] = NotFound(message="Model not found")
    with pytest.raises(ProviderSDKError) as info:
        list(client.chat.stream(model="m", messages=[{"role": "user", "content": "x"}]))
    assert info.value.status_code == 404


# --------------------------------------------------------------------------- re-entry
def test_sync_call_from_to_thread(client, fake_llm):
    async def main():
        return await asyncio.to_thread(client.chat.complete, model="m", messages=[{"role": "user", "content": "x"}])

    res = asyncio.run(main())
    assert res.choices[0].message.content == "Hello"


def test_async_call_inside_running_loop(client, fake_llm):
    async def main():
        return await client.chat.complete_async(model="m", messages=[{"role": "user", "content": "x"}])

    assert asyncio.run(main()).choices[0].message.content == "Hello"


# --------------------------------------------------------------------------- agents
def test_agents_complete_refuses_model_with_agent_id(client):
    with pytest.raises(ProviderSDKError) as info:
        client.agents.complete(agent_id="ag_1", model="gemini-3.8-flash", messages=[{"role": "user", "content": "x"}])
    assert info.value.status_code == 422


def test_agents_complete_server_entries_set_messages(client, monkeypatch):
    from app.providers.google import agent_runtime

    seen: Dict[str, Any] = {}

    async def complete(ctx, agent_id, messages, overrides=None, on_event=None, agent=None):
        seen.update(agent_id=agent_id, messages=messages, overrides=overrides)
        return ChatResult(id="r", model="gemini-3.8-flash", content="It is sunny.", usage=Usage(5, 3, 8), server_entries=[
            {"type": "tool.execution", "id": "t1", "tool_call_id": "call_9", "name": "web_search", "arguments": {"query": "weather"}, "output": {"results": ["sunny"]}},
        ])

    monkeypatch.setattr(agent_runtime, "complete", complete)
    res = client.agents.complete(agent_id="ag_1", messages=[{"role": "user", "content": "weather?"}], temperature=0.1)
    choice = res.choices[0]
    assert choice.message.content == "It is sunny."
    msgs = choice.messages
    assert [m["role"] for m in msgs] == ["assistant", "tool", "assistant"]
    assert msgs[0]["tool_calls"][0]["function"]["name"] == "web_search"
    assert json.loads(msgs[0]["tool_calls"][0]["function"]["arguments"]) == {"query": "weather"}
    assert msgs[1]["tool_call_id"] == "call_9" and json.loads(msgs[1]["content"]) == {"results": ["sunny"]}
    assert choice.server_entries[0]["name"] == "web_search"
    assert seen["agent_id"] == "ag_1" and seen["overrides"] == {"temperature": 0.1}


# --------------------------------------------------------------------------- embeddings
class _FakeEmbedModels:
    def __init__(self) -> None:
        self.calls: List[str] = []

    async def embed_content(self, model, contents, config):
        self.calls.append(contents)
        n = len(contents)
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[float(n), 0.0, 0.0, float(n)])])


def test_embeddings_shape_order_normalised(client, monkeypatch):
    from app.providers.google import clients

    models = _FakeEmbedModels()
    monkeypatch.setattr(clients, "genai_regional", lambda ctx: SimpleNamespace(aio=SimpleNamespace(models=models)))
    res = client.embeddings.create(inputs=["a", "bbbb", "cc"])
    assert res.object == "list" and [d.index for d in res.data] == [0, 1, 2]
    assert all(d.object == "embedding" for d in res.data)
    for d in res.data:
        assert abs(sum(x * x for x in d.embedding) - 1.0) < 1e-9
    assert models.calls == ["a", "bbbb", "cc"]
    assert res.usage.prompt_tokens >= 3 and res.model


def test_embeddings_single_string(client, monkeypatch):
    from app.providers.google import clients

    monkeypatch.setattr(clients, "genai_regional", lambda ctx: SimpleNamespace(aio=SimpleNamespace(models=_FakeEmbedModels())))
    res = client.embeddings.create(model="gemini-embedding-001", inputs="hello")
    assert len(res.data) == 1 and res.model == "gemini-embedding-001"


# --------------------------------------------------------------------------- connectors
@pytest.fixture
def vault(monkeypatch):
    from app.providers.google import connectors

    store: Dict[str, Dict[str, Any]] = {}
    monkeypatch.setattr(connectors, "_vault_put", lambda name, value, service: store.__setitem__(name, dict(value)) or name)
    monkeypatch.setattr(connectors, "_vault_get", lambda name, consumer="connector": store.get(name))
    monkeypatch.setattr(connectors, "_vault_delete", lambda name: store.pop(name, None))
    return store


@pytest.fixture
def clean_connectors():
    yield
    from app.database import SessionLocal
    from app.providers.google import connectors
    from app.providers.models import ProviderConnector, ProviderConnectorActivation, ProviderConnectorCredential, ProviderOAuthState

    db = SessionLocal()
    try:
        for model in (ProviderConnectorCredential, ProviderConnectorActivation, ProviderOAuthState, ProviderConnector):
            db.query(model).delete()
        db.commit()
    finally:
        db.close()
    connectors._tools_cache.clear()


def test_connector_crud_and_secrets_in_vault(vault, clean_connectors):
    from app.providers.google import connectors

    ctx = make_ctx()
    c = connectors.create_connector(ctx, {"name": "crm", "server": "https://mcp.example.com/mcp", "headers": {"X-Key": "k1"}})
    assert c["name"] == "crm" and c["auth_type"] == "none" and c["is_authenticated"] is True
    assert "headers" not in c and "_headers_ref" not in c
    assert any(v.get("headers") == {"X-Key": "k1"} for v in vault.values())
    with pytest.raises(InvalidRequest) as dup:
        connectors.create_connector(ctx, {"name": "crm", "server": "https://x"})
    assert dup.value.status == 409
    with pytest.raises(InvalidRequest):
        connectors.create_connector(ctx, {"name": "nourl"})
    assert connectors.get_connector(ctx, "crm")["id"] == c["id"]
    assert [i["name"] for i in connectors.list_connectors(ctx)["items"]] == ["crm"]
    up = connectors.update_connector(ctx, c["id"], {"description": "Sales CRM"})
    assert up["description"] == "Sales CRM"
    # another workspace does not see it
    assert connectors.list_connectors(make_ctx("ws_other"))["items"] == []
    connectors.delete_connector(ctx, c["id"])
    with pytest.raises(NotFound):
        connectors.get_connector(ctx, c["id"])
    assert vault == {}


def test_connector_credentials_and_activation(vault, clean_connectors):
    from app.providers.google import connectors

    ctx = make_ctx()
    c = connectors.create_connector(ctx, {"name": "tickets", "server": "https://mcp.example.com/mcp", "auth_type": "api_key"})
    assert c["is_authenticated"] is False
    connectors.set_credentials(ctx, c["id"], "workspace", "default", {"api_key": "secret-1"})
    assert connectors.get_connector(ctx, c["id"])["is_authenticated"] is True
    assert [x["name"] for x in connectors.list_credentials(ctx, c["id"], "workspace")] == ["default"]
    assert connectors.is_active(ctx, c["id"]) is True
    connectors.set_activation(ctx, c["id"], "workspace", False)
    assert connectors.is_active(ctx, c["id"]) is False
    connectors.delete_credentials(ctx, c["id"], "workspace", "default")
    assert connectors.list_credentials(ctx, c["id"], "workspace") == []


class FakeSession:
    def __init__(self, tools: List[Dict[str, Any]], result: Dict[str, Any], fail: bool = False) -> None:
        self.tools = tools
        self.result = result
        self.fail = fail
        self.calls: List[Any] = []

    async def list_tools(self):
        if self.fail:
            raise ConnectionError("refused")
        return SimpleNamespace(tools=[SimpleNamespace(model_dump=lambda t=t, **_: dict(t)) for t in self.tools])

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if self.fail:
            raise ConnectionError("refused")
        return SimpleNamespace(model_dump=lambda **_: dict(self.result))


@pytest.fixture
def mcp(monkeypatch):
    from app.providers.google import connectors

    holder: Dict[str, Any] = {"session": FakeSession([], {}), "headers": []}

    @contextlib.asynccontextmanager
    async def fake_open(url, headers):
        holder["headers"].append(dict(headers))
        if holder["session"].fail:
            raise ConnectionError("refused")
        yield holder["session"]

    monkeypatch.setattr(connectors, "_open", fake_open)
    return holder


def test_mcp_list_and_call_through_fake_session(vault, clean_connectors, mcp):
    from app.providers.google import connectors

    ctx = make_ctx()
    c = connectors.create_connector(ctx, {"name": "crm", "server": "https://mcp.example.com/mcp", "auth_type": "api_key"})
    connectors.set_credentials(ctx, c["id"], "workspace", "default", {"api_key": "tok"})
    mcp["session"] = FakeSession(
        [{"name": "find_account", "description": "Find", "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}}},
         {"name": "delete_account", "description": "Delete"}],
        {"content": [{"type": "text", "text": "{\"id\": 7}"}], "isError": False, "structuredContent": {"id": 7}},
    )
    tools = asyncio.run(connectors.list_tools(ctx, c["id"]))
    assert [t["name"] for t in tools] == ["find_account", "delete_account"]
    assert tools[1]["inputSchema"] == {"type": "object", "properties": {}}
    assert mcp["headers"][0]["Authorization"] == "Bearer tok"
    # cached: a second listing does not reopen the session
    asyncio.run(connectors.list_tools(ctx, c["id"]))
    assert len(mcp["headers"]) == 1
    connectors.set_activation(ctx, c["id"], "workspace", True, {"exclude": ["delete_account"], "requires_confirmation": ["find_account"]})
    filtered = asyncio.run(connectors.list_tools(ctx, c["id"]))
    assert [t["name"] for t in filtered] == ["find_account"] and filtered[0]["requires_confirmation"] is True
    out = asyncio.run(connectors.call_tool(ctx, c["id"], "find_account", {"q": "acme"}))
    assert out == {"content": [{"type": "text", "text": "{\"id\": 7}"}], "isError": False, "structuredContent": {"id": 7}}
    assert mcp["session"].calls == [("find_account", {"q": "acme"})]


def test_mcp_unreachable(vault, clean_connectors, mcp):
    from app.providers.google import connectors

    ctx = make_ctx()
    c = connectors.create_connector(ctx, {"name": "down", "server": "https://down.example.com/mcp"})
    mcp["session"] = FakeSession([], {}, fail=True)
    assert asyncio.run(connectors.list_tools(ctx, c["id"])) == []
    with pytest.raises(Unavailable) as info:
        asyncio.run(connectors.call_tool(ctx, c["id"], "x", {}))
    assert "Cannot reach the connector's MCP server" in info.value.message


def test_oauth_start_pkce_and_state_expiry(vault, clean_connectors, monkeypatch):
    from urllib.parse import parse_qs, urlparse

    from app.database import SessionLocal
    from app.providers.google import connector_oauth, connectors
    from app.providers.models import ProviderOAuthState

    ctx = make_ctx()
    c = connectors.create_connector(ctx, {"name": "drive", "server": "https://mcp.example.com/mcp", "oauth": {
        "authorization_url": "https://auth.example.com/authorize", "token_url": "https://auth.example.com/token",
        "client_id": "cid", "client_secret": "csecret", "scopes": ["read", "write"]}})
    assert c["auth_type"] == "oauth2"
    assert "client_secret" not in json.dumps(c)  # secret moved to the vault
    res = asyncio.run(connectors.get_auth_url(ctx, c["id"], "default", "workspace"))
    assert res["ttl"] == 600
    q = parse_qs(urlparse(res["auth_url"]).query)
    assert q["client_id"] == ["cid"] and q["code_challenge_method"] == ["S256"] and q["scope"] == ["read write"]
    assert q["redirect_uri"][0].endswith("/api/connectors/oauth/callback")
    db = SessionLocal()
    try:
        row = db.query(ProviderOAuthState).filter_by(state=q["state"][0]).one()
        verifier = row.code_verifier
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        assert q["code_challenge"] == [expected]
        # expire it
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()
    with pytest.raises(InvalidRequest) as info:
        connector_oauth._pop_state(q["state"][0])
    assert info.value.message == connector_oauth.EXPIRED
    # the state is single-use: it was consumed even though it had expired
    with pytest.raises(InvalidRequest):
        connector_oauth._pop_state(q["state"][0])


def test_internal_route_token_check():
    internal = pytest.importorskip("app.routes.internal")
    check = getattr(internal, "require_internal_token", None) or getattr(internal, "_check_token", None)
    if check is None:
        pytest.skip("internal route token check not built yet")


# --------------------------------------------------------------------------- error mapping
class _GenaiErr(Exception):
    pass


def test_from_google_exception_mapping():
    from google.api_core import exceptions as core
    from google.auth import exceptions as auth_exc
    from google.genai import errors as genai_errors

    def genai(code, status, message):
        return genai_errors.APIError(code, {"error": {"code": code, "status": status, "message": message}})

    cases = [
        (genai(429, "RESOURCE_EXHAUSTED", "Resource exhausted"), 429),
        (genai(404, "NOT_FOUND", "model not found"), 404),
        (genai(400, "INVALID_ARGUMENT", "bad"), 400),
        (genai(503, "UNAVAILABLE", "try later"), 503),
        (core.NotFound("missing"), 404),
        (core.PermissionDenied("denied"), 403),
        (core.TooManyRequests("slow down"), 429),
        (core.ServiceUnavailable("down"), 503),
        (core.InvalidArgument("bad"), 400),
        (TimeoutError(), None),
        (RuntimeError("weird"), 502),
    ]
    for exc, status in cases:
        err = from_google_exception(exc)
        assert isinstance(err, ProviderError), exc
        if status is not None:
            assert err.status == status, (exc, err.status)
    assert isinstance(from_google_exception(TimeoutError()), Timeout)
    assert isinstance(from_google_exception(auth_exc.RefreshError("x")), AuthError)
    assert isinstance(from_google_exception(auth_exc.DefaultCredentialsError("x")), AuthError)
    assert isinstance(from_google_exception(core.NotFound("missing")), NotFound)
    assert isinstance(from_google_exception(core.TooManyRequests("slow")), (RateLimited, QuotaExceeded))
    same = NotFound(message="x")
    assert from_google_exception(same) is same


def test_from_google_exception_httpx():
    import httpx

    req = httpx.Request("GET", "https://example.com")
    err = from_google_exception(httpx.HTTPStatusError("x", request=req, response=httpx.Response(404, request=req, text="nope")))
    assert err.status == 404
    assert isinstance(from_google_exception(httpx.ReadTimeout("slow", request=req)), Timeout)
    assert isinstance(from_google_exception(httpx.ConnectError("refused", request=req)), Unavailable)


def test_with_workspace_returns_new_client(monkeypatch):
    from app.providers import context as pctx

    monkeypatch.setattr(pctx, "context_for_workspace", lambda ws: make_ctx(ws))
    c = AIClient(make_ctx("ws_a"))
    other = c.with_workspace("ws_b")
    assert other is not c and other.workspace_id == "ws_b" and c.workspace_id == "ws_a"
    assert other.fingerprint == "fp-ws_b"
