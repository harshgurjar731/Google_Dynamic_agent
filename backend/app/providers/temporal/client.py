"""One shared Temporal client per event loop, with TLS / API-key options and the
custom search attributes the app's visibility queries need.

Temporal clients are bound to the event loop they were created on, so the cache is
keyed by ``id(asyncio.get_running_loop())`` (the API loop and the AI client's
background loop each get their own). After a failed connect, the next attempt waits
an exponential backoff (1 s doubling to 30 s).
"""
from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import logging
import time
from typing import Any, Coroutine, Dict, Optional, Tuple

from app.config import settings
from app.providers.errors import Unavailable

logger = logging.getLogger(__name__)

SEARCH_ATTRIBUTE_NAMES = ("WorkspaceId", "WorkflowName", "UserId", "DeploymentName")
UNREACHABLE = "The workflow server is not reachable"
RETENTION_DAYS = 30

_clients: Dict[int, Any] = {}
_locks: Dict[int, asyncio.Lock] = {}
_backoff: Dict[str, Tuple[float, float]] = {}  # address -> (next_try_at, delay)


def _keys():
    from temporalio.common import SearchAttributeKey

    return {name: SearchAttributeKey.for_keyword(name) for name in SEARCH_ATTRIBUTE_NAMES}


class _Keys:
    """Lazy typed search-attribute keys (``SEARCH_ATTRIBUTES.WorkspaceId`` ...)."""

    def __getattr__(self, name: str) -> Any:
        keys = _keys()
        if name not in keys:
            raise AttributeError(name)
        return keys[name]


SEARCH_ATTRIBUTES = _Keys()


def _pem(value: str) -> Optional[bytes]:
    value = (value or "").strip()
    if not value:
        return None
    if "-----BEGIN" in value:
        return value.encode("utf-8")
    try:
        return base64.b64decode(value)
    except Exception:
        return value.encode("utf-8")


def tls_config() -> Any:
    """``TLSConfig`` from TEMPORAL_TLS_* (PEM or base64), True for Temporal Cloud API keys, else None."""
    from temporalio.client import TLSConfig

    cert, key, ca = _pem(settings.TEMPORAL_TLS_CERT), _pem(settings.TEMPORAL_TLS_KEY), _pem(settings.TEMPORAL_TLS_CA)
    if cert or key or ca:
        return TLSConfig(client_cert=cert, client_private_key=key, server_root_ca_cert=ca)
    if settings.TEMPORAL_API_KEY:
        return True
    return None


async def _connect() -> Any:
    from temporalio.client import Client

    addr = settings.TEMPORAL_ADDRESS
    next_at, delay = _backoff.get(addr, (0.0, 0.0))
    if time.monotonic() < next_at:
        raise Unavailable(message=UNREACHABLE)
    try:
        client = await Client.connect(
            addr,
            namespace=settings.TEMPORAL_NAMESPACE,
            tls=tls_config(),
            api_key=settings.TEMPORAL_API_KEY or None,
        )
    except Exception as exc:
        delay = min(30.0, max(1.0, delay * 2 if delay else 1.0))
        _backoff[addr] = (time.monotonic() + delay, delay)
        logger.warning("Temporal connect to %s failed (%s); next try in %.0fs", addr, type(exc).__name__, delay)
        raise Unavailable(message=UNREACHABLE) from exc
    _backoff.pop(addr, None)
    return client


async def get_client() -> Any:
    loop_id = id(asyncio.get_running_loop())
    client = _clients.get(loop_id)
    if client is not None:
        return client
    lock = _locks.setdefault(loop_id, asyncio.Lock())
    async with lock:
        client = _clients.get(loop_id)
        if client is None:
            client = await _connect()
            _clients[loop_id] = client
    return client


def forget() -> None:
    """Drop cached clients (after a settings change or in tests)."""
    _clients.clear()
    _locks.clear()
    _backoff.clear()


async def ping(timeout: float = 3.0) -> bool:
    """Health: connect and ``describe_namespace`` within ``timeout`` seconds; raises when either fails."""
    from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest

    async def _check() -> bool:
        client = await get_client()
        await client.workflow_service.describe_namespace(DescribeNamespaceRequest(namespace=settings.TEMPORAL_NAMESPACE))
        return True

    return await asyncio.wait_for(_check(), timeout)


async def ensure_namespace() -> bool:
    """Register ``TEMPORAL_NAMESPACE`` if missing (auto-setup normally creates it)."""
    from google.protobuf.duration_pb2 import Duration
    from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest, RegisterNamespaceRequest

    client = await get_client()
    try:
        await client.workflow_service.describe_namespace(DescribeNamespaceRequest(namespace=settings.TEMPORAL_NAMESPACE))
        return False
    except Exception:
        pass
    try:
        await client.workflow_service.register_namespace(RegisterNamespaceRequest(
            namespace=settings.TEMPORAL_NAMESPACE,
            workflow_execution_retention_period=Duration(seconds=RETENTION_DAYS * 86400),
        ))
        return True
    except Exception as exc:
        if "already" in str(exc).lower():
            return False
        raise


async def ensure_search_attributes() -> list:
    """Create the Keyword search attributes; "already exists" is ignored. Returns those added."""
    from temporalio.api.enums.v1 import IndexedValueType
    from temporalio.api.operatorservice.v1 import AddSearchAttributesRequest, ListSearchAttributesRequest

    client = await get_client()
    existing: set = set()
    try:
        resp = await client.operator_service.list_search_attributes(ListSearchAttributesRequest(namespace=settings.TEMPORAL_NAMESPACE))
        existing = set(resp.custom_attributes.keys())
    except Exception as exc:
        logger.debug("list_search_attributes failed: %s", exc)
    missing = [n for n in SEARCH_ATTRIBUTE_NAMES if n not in existing]
    if not missing:
        return []
    try:
        await client.operator_service.add_search_attributes(AddSearchAttributesRequest(
            namespace=settings.TEMPORAL_NAMESPACE,
            search_attributes={n: IndexedValueType.INDEXED_VALUE_TYPE_KEYWORD for n in missing},
        ))
    except Exception as exc:
        if "already" not in str(exc).lower():
            raise
    return missing


def run_sync(coro: Coroutine[Any, Any, Any], timeout: Optional[float] = None) -> Any:
    """Run a coroutine from synchronous code (in a fresh loop on a worker thread when a loop is running)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result(timeout)
