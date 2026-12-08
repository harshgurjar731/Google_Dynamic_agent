"""Provider layer: the one import the rest of the backend uses to reach Google
Cloud and Temporal-backed capabilities.

Google SDK modules are imported lazily inside the adapters, so importing this
package stays cheap (pytest collection, Tool Service-free tests).
"""
from __future__ import annotations

from typing import Any

from app.providers.context import current_context, platform_context
from app.providers.errors import (
    AuthError,
    InvalidRequest,
    NotFound,
    ProviderError,
    QuotaExceeded,
    RateLimited,
    SafetyBlocked,
    Timeout,
    Unavailable,
)


def get_provider_client() -> Any:
    """The ``AIClient`` for the current workspace (cached per workspace + credential fingerprint)."""
    from app.dependencies import get_ai_client

    return get_ai_client()


def platform_client() -> Any:
    """The platform ``AIClient`` (background work, boot tasks)."""
    from app import dependencies

    if dependencies._platform_client is None:
        dependencies.init_provider()
    return dependencies._platform_client


__all__ = [
    "get_provider_client",
    "platform_client",
    "current_context",
    "platform_context",
    "ProviderError",
    "AuthError",
    "InvalidRequest",
    "NotFound",
    "QuotaExceeded",
    "RateLimited",
    "SafetyBlocked",
    "Timeout",
    "Unavailable",
]
