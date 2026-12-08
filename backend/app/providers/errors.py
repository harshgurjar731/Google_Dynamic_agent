"""One error vocabulary for every provider call.

Callers keep their retry, hedge and HTTP-status behaviour whichever Google API (or
Temporal) failed. Messages are human readable and never include credentials or
request bodies.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


class ProviderError(Exception):
    status: int = 502
    code: str = "provider_error"
    retryable: bool = False

    def __init__(
        self,
        status: Optional[int] = None,
        code: Optional[str] = None,
        message: str = "",
        retryable: Optional[bool] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        if status is not None:
            self.status = int(status)
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = bool(retryable)
        self.message = message or self.code
        self.details = details or {}
        super().__init__(self.message)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(status={self.status}, code={self.code!r}, message={self.message!r})"


class AuthError(ProviderError):
    status = 401
    code = "auth_error"


class NotFound(ProviderError):
    status = 404
    code = "not_found"


class InvalidRequest(ProviderError):
    status = 400
    code = "invalid_request"


class RateLimited(ProviderError):
    status = 429
    code = "rate_limited"
    retryable = True


class Unavailable(ProviderError):
    status = 503
    code = "unavailable"
    retryable = True


class QuotaExceeded(ProviderError):
    """429 caused by an exhausted quota: not retryable within a minute."""

    status = 429
    code = "quota_exceeded"
    retryable = False


class SafetyBlocked(ProviderError):
    status = 400
    code = "safety_blocked"


class Timeout(ProviderError):
    status = 504
    code = "timeout"
    retryable = True


# gRPC status name -> HTTP status
GRPC_STATUS = {
    "RESOURCE_EXHAUSTED": 429,
    "UNAVAILABLE": 503,
    "DEADLINE_EXCEEDED": 504,
    "PERMISSION_DENIED": 403,
    "UNAUTHENTICATED": 401,
    "NOT_FOUND": 404,
    "INVALID_ARGUMENT": 400,
    "FAILED_PRECONDITION": 400,
    "ALREADY_EXISTS": 409,
    "ABORTED": 409,
    "INTERNAL": 502,
    "UNKNOWN": 502,
    "CANCELLED": 499,
}

_QUOTA_MARKERS = ("QUOTA_EXCEEDED", "quota exceeded", "Quota exceeded", "exceeded quota")


def _clip(text: Any, n: int = 400) -> str:
    s = str(text or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _is_quota(message: str, details: Any) -> bool:
    blob = f"{message} {details!r}"
    if "RATE_LIMIT_EXCEEDED" in blob:
        return False
    return any(m in blob for m in _QUOTA_MARKERS)


def for_status(status: int, message: str, details: Optional[Dict[str, Any]] = None) -> ProviderError:
    """Build the right subclass for an HTTP status."""
    details = details or {}
    if status in (401, 403):
        return AuthError(status=status, message=message, details=details)
    if status == 404:
        return NotFound(message=message, details=details)
    if status in (400, 422):
        return InvalidRequest(status=status, message=message, details=details)
    if status == 429:
        if _is_quota(message, details):
            return QuotaExceeded(message=message, details=details)
        return RateLimited(message=message, details=details)
    if status == 504:
        return Timeout(message=message, details=details)
    if status in (500, 502, 503):
        return Unavailable(status=status, message=message, details=details)
    return ProviderError(status=status or 502, message=message, details=details)


def from_google_exception(exc: BaseException) -> ProviderError:
    """Convert any SDK / transport exception into a ProviderError (idempotent)."""
    if isinstance(exc, ProviderError):
        return exc

    # google-genai
    try:
        from google.genai import errors as genai_errors

        if isinstance(exc, genai_errors.APIError):
            status = int(getattr(exc, "code", 0) or 0)
            st = getattr(exc, "status", None)
            if not status and st in GRPC_STATUS:
                status = GRPC_STATUS[st]
            message = _clip(getattr(exc, "message", None) or str(exc))
            details = getattr(exc, "details", None)
            return for_status(status or 502, message, {"status": st, "details": details} if details else {"status": st})
    except ImportError:  # pragma: no cover
        pass

    # google-api-core (Storage, Document AI, Speech, Model Armor, Trace, Logging)
    try:
        from google.api_core import exceptions as core_exc

        if isinstance(exc, core_exc.GoogleAPICallError):
            status = int(getattr(exc, "code", 0) or 0)
            grpc_status = getattr(exc, "grpc_status_code", None)
            if not status and grpc_status is not None:
                status = GRPC_STATUS.get(getattr(grpc_status, "name", ""), 502)
            message = _clip(getattr(exc, "message", None) or str(exc))
            reasons = [getattr(d, "reason", None) for d in (getattr(exc, "details", None) or [])]
            return for_status(status or 502, message, {"reasons": [r for r in reasons if r]})
        if isinstance(exc, core_exc.RetryError):
            return Unavailable(message=_clip(str(exc)))
    except ImportError:  # pragma: no cover
        pass

    # google-auth
    try:
        from google.auth import exceptions as auth_exc

        if isinstance(exc, auth_exc.RefreshError):
            return AuthError(message="Google rejected the credentials")
        if isinstance(exc, auth_exc.DefaultCredentialsError):
            return AuthError(message="Google credentials are not available")
    except ImportError:  # pragma: no cover
        pass

    # Temporal
    try:
        from temporalio.service import RPCError, RPCStatusCode

        if isinstance(exc, RPCError):
            name = RPCStatusCode(exc.status).name if exc.status is not None else "UNKNOWN"
            return for_status(GRPC_STATUS.get(name, 502), _clip(exc.message or str(exc)), {"status": name})
    except ImportError:  # pragma: no cover
        pass

    # httpx
    try:
        import httpx

        if isinstance(exc, httpx.HTTPStatusError):
            return for_status(exc.response.status_code, _clip(exc.response.text or str(exc)))
        if isinstance(exc, httpx.TimeoutException):
            return Timeout(message="The request to Google timed out")
        if isinstance(exc, httpx.TransportError):
            return Unavailable(message=_clip(f"Network error: {exc}"))
    except ImportError:  # pragma: no cover
        pass

    if isinstance(exc, TimeoutError):
        return Timeout(message="The request timed out")
    return ProviderError(502, "provider_error", _clip(str(exc) or type(exc).__name__))


def is_rate_limit(exc: BaseException) -> bool:
    try:
        err = from_google_exception(exc)
    except Exception:
        return False
    return isinstance(err, RateLimited)


def is_transient(exc: BaseException) -> bool:
    try:
        err = from_google_exception(exc)
    except Exception:
        return False
    return bool(err.retryable)


__all__ = [
    "ProviderError",
    "AuthError",
    "NotFound",
    "InvalidRequest",
    "RateLimited",
    "Unavailable",
    "QuotaExceeded",
    "SafetyBlocked",
    "Timeout",
    "from_google_exception",
    "for_status",
    "is_rate_limit",
    "is_transient",
]
