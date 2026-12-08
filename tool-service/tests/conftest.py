"""Tool Service test setup.

The database, the dynamic-tools directory and the runtime settings point at a
temporary directory *before* ``app`` is imported (settings and the engine are built
at import time). No test calls a model: the Gemini client factory is replaced by a
fake, and ``fake_llm`` scripts ``app.llm.complete`` / ``complete_json``.
"""
from __future__ import annotations

import os
import sys
import tempfile
from typing import Any, Dict, List, Optional

import pytest

_TMP = tempfile.mkdtemp(prefix="tool-service-tests-")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_TMP, "test.db").replace("\\", "/")
os.environ["DYNAMIC_TOOLS_DIR"] = os.path.join(_TMP, "dynamic_tools")
os.environ["AUTO_APPROVE_DYNAMIC_TOOLS"] = "true"
os.environ["GOOGLE_CLOUD_PROJECT"] = "test-project"
os.environ["TOOL_MODEL_MAX_ATTEMPTS"] = "1"
os.environ["STRICT_ACTIVITY_SPEC"] = "true"
os.environ["RUNTIME_SETTINGS_PATH"] = os.path.join(_TMP, "runtime_settings.json")
os.makedirs(os.environ["DYNAMIC_TOOLS_DIR"], exist_ok=True)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal, init_db  # noqa: E402

init_db()


class FakeGenaiClient:
    """Stands in for ``google.genai.Client``: any unscripted model call fails loudly."""

    class _Models:
        def generate_content(self, **kwargs: Any) -> Any:
            raise AssertionError("a test called Gemini without scripting it")

    def __init__(self) -> None:
        self.models = self._Models()


@pytest.fixture(autouse=True)
def _no_real_gemini(monkeypatch):
    from app.llm import google_genai, speed

    fake = FakeGenaiClient()
    monkeypatch.setattr(google_genai, "client", lambda: fake)
    speed.reset()
    yield fake
    speed.reset()


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def clean_db(db):
    from app.models import SynthesisJob, ToolRecord

    db.query(SynthesisJob).delete()
    db.query(ToolRecord).delete()
    db.commit()
    try:
        from app import registry  # type: ignore

        clear = getattr(registry, "clear_cache", None) or getattr(registry, "reset", None)
        if callable(clear):
            clear()
    except ImportError:
        pass
    yield db


class FakeLLM:
    """Scripted ``complete`` / ``complete_json``.

    ``codes`` answer code calls (``complete``) in order and raise when they run out;
    ``json_answers`` maps a role to an answer (an Exception is raised instead).
    """

    def __init__(self, codes: Optional[List[str]] = None, json_answers: Optional[Dict[str, Any]] = None) -> None:
        self.codes = list(codes or [])
        self.json_answers = dict(json_answers or {})
        self.calls: List[Dict[str, Any]] = []

    def complete(self, role: str, messages: List[Dict[str, Any]], json_mode: bool = False):
        self.calls.append({"role": role, "messages": messages, "json": json_mode})
        if not self.codes:
            raise AssertionError(f"FakeLLM ran out of scripted answers for '{role}'")
        return self.codes.pop(0), "fake-model"

    def complete_json(self, role: str, messages: List[Dict[str, Any]]):
        self.calls.append({"role": role, "messages": messages, "json": True})
        if role not in self.json_answers:
            raise AssertionError(f"FakeLLM has no JSON answer for '{role}'")
        answer = self.json_answers[role]
        if isinstance(answer, Exception):
            raise answer
        return answer, "fake-model"

    def roles(self) -> List[str]:
        return [c["role"] for c in self.calls]


@pytest.fixture
def fake_llm(monkeypatch):
    import app.llm as llm_pkg
    from app.llm import client as llm_client

    def install(codes: Optional[List[str]] = None, json_answers: Optional[Dict[str, Any]] = None) -> FakeLLM:
        fake = FakeLLM(codes, json_answers)
        for mod in (llm_pkg, llm_client):
            monkeypatch.setattr(mod, "complete", fake.complete)
            monkeypatch.setattr(mod, "complete_json", fake.complete_json)
        return fake

    return install
