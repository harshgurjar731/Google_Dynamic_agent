"""Shared pytest setup.

Makes ``app`` importable, uses dummy Google credentials (``AnonymousCredentials``,
project ``test-project``, bucket ``test-bucket``), isolates Settings-page values,
the model catalog and the application database in a temporary directory, gives
every test an empty knowledge store, and signs every request in as an
all-permissions user (or a platform admin with the same email) unless the test is
marked ``real_auth``. Tests override ``get_ai_client`` where they need a client.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

_TMP = tempfile.mkdtemp(prefix="backend_settings_")
os.environ.setdefault("GOOGLE_CLOUD_PROJECT", "test-project")
os.environ.setdefault("GCS_BUCKET", "test-bucket")
os.environ["RUNTIME_SETTINGS_PATH"] = os.path.join(_TMP, "runtime_settings.json")
os.environ["MODEL_CATALOG_PATH"] = os.path.join(_TMP, "model_catalog.json")
# The application database lives in the temporary directory too (never the developer's sql_app.db).
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_TMP, "sql_app.db").replace("\\", "/")
os.environ.setdefault("INTERNAL_API_TOKEN", "test-internal-token")
os.environ.setdefault("WORKFLOW_WORKER_ENABLED", "false")
os.environ.setdefault("OBSERVABILITY_ENABLED", "false")

import pytest  # noqa: E402


def _has(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def pytest_configure(config):
    config.addinivalue_line("markers", "real_auth: run without the signed-in test principal")


@pytest.fixture(autouse=True)
def _anonymous_google(monkeypatch):
    """Platform credentials are AnonymousCredentials; no test ever reaches Google."""
    from google.auth.credentials import AnonymousCredentials

    from app.providers import context as pctx
    from app.providers.google import clients, credentials

    monkeypatch.setattr(credentials, "load_platform_credentials", lambda *a, **k: (AnonymousCredentials(), "test-project"))
    monkeypatch.setattr(credentials, "_metadata_email", lambda: None)  # never probe the GCE metadata server
    pctx.reset()
    clients.clear()
    yield
    pctx.reset()
    clients.clear()


@pytest.fixture(scope="session", autouse=True)
def _app_db():
    """Create every application table in the temporary database."""
    from app import database

    for module in ("app.auth.models", "app.providers.models", "app.vault.models", "app.catalog.models", "app.knowledge.models",
                   "app.process.models", "app.safety.models", "app.runs.models"):
        if _has(module):
            __import__(module)
    if database.engine is not None:
        database.Base.metadata.create_all(bind=database.engine)
    yield database


@pytest.fixture(scope="session")
def _empty_knowledge_db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base

    for module in ("app.catalog.models", "app.knowledge.models", "app.process.models"):
        if _has(module):
            __import__(module)
    engine = create_engine("sqlite:///" + os.path.join(_TMP, "knowledge.db").replace("\\", "/"), connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(autouse=True)
def _isolated_knowledge(monkeypatch, _empty_knowledge_db):
    """Guidance is on by default and every pipeline run reads the knowledge store."""
    if _has("app.knowledge.store"):
        import app.knowledge.store as store

        monkeypatch.setattr(store, "SessionLocal", _empty_knowledge_db, raising=False)
    yield


@pytest.fixture(autouse=True)
def _signed_in(request, monkeypatch):
    if request.node.get_closest_marker("real_auth") or not _has("app.auth.middleware"):
        yield
        return
    from app.auth import middleware
    from app.auth.context import Principal

    try:
        from app.auth.permissions import PERMISSION_KEYS
    except Exception:  # pragma: no cover - permissions module not built yet
        PERMISSION_KEYS = ()
    email = "test@example.com"
    user = Principal(id="test-user", email=email, kind="user", permissions=frozenset(PERMISSION_KEYS), workspace_id=None)
    admin = Principal(id="test-admin", email=email, kind="admin", permissions=frozenset(PERMISSION_KEYS), workspace_id=None)

    async def resolve(kind, token=None, *args, **kwargs):
        # Same signature as middleware.resolve(kind, token): every request is signed in, with or without cookies.
        return admin if kind == "admin" else user

    monkeypatch.setattr(middleware, "resolve", resolve, raising=False)
    yield
