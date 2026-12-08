"""Auth configuration, read only from environment variables.

Deliberately not part of ``app.config.Settings``: those are editable through the API,
and the rules that protect the API must not be. Values are read live on every call.
"""
from __future__ import annotations

import os
from typing import Tuple

USER_COOKIE = "mdat_session"
ADMIN_COOKIE = "mdat_admin"
IP_WINDOW_SECONDS = 300


def _int(name: str, default: int, lo: int, hi: int) -> int:
    raw = os.environ.get(name)
    try:
        value = int(str(raw).strip()) if raw not in (None, "") else default
    except (TypeError, ValueError):
        value = default
    return max(lo, min(hi, value))


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def user_idle_minutes() -> int:
    return _int("AUTH_SESSION_IDLE_MINUTES", 720, 5, 43200)


def user_max_hours() -> int:
    return _int("AUTH_SESSION_MAX_HOURS", 168, 1, 2160)


def admin_idle_minutes() -> int:
    return _int("AUTH_ADMIN_IDLE_MINUTES", 30, 5, 1440)


def admin_max_hours() -> int:
    return _int("AUTH_ADMIN_MAX_HOURS", 12, 1, 168)


def cookie_secure_mode() -> str:
    mode = (os.environ.get("AUTH_COOKIE_SECURE") or "auto").strip().lower()
    return mode if mode in ("auto", "true", "false") else "auto"


def max_failed_logins() -> int:
    return _int("AUTH_MAX_FAILED_LOGINS", 5, 3, 50)


def lockout_minutes() -> int:
    return _int("AUTH_LOCKOUT_MINUTES", 15, 1, 1440)


def ip_attempts_per_window() -> int:
    return _int("AUTH_IP_ATTEMPTS", 30, 5, 1000)


def invite_days() -> int:
    return _int("AUTH_INVITE_DAYS", 7, 1, 30)


def reset_hours() -> int:
    return _int("AUTH_RESET_HOURS", 24, 1, 168)


def bootstrap_admin() -> Tuple[str, str, str]:
    email = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
    password = os.environ.get("ADMIN_INITIAL_PASSWORD") or ""
    name = (os.environ.get("ADMIN_NAME") or "").strip() or "Platform admin"
    return email, password, name


def trust_forwarded_for() -> bool:
    """On by default (Caddy / Vite proxy in front). Turn off when the backend is exposed directly."""
    return _bool("AUTH_TRUST_PROXY", True)
