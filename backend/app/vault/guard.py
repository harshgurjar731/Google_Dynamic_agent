"""The optional vault admin token.

When ``VAULT_ADMIN_TOKEN`` is set, vault write and reveal routes require the header
``X-Vault-Token``. (Older wording said the backend has no user accounts; that predates
RBAC — the guard is now an extra layer on top of role permissions.) Reading which
entries exist stays open, because builds and prerequisite checks need it. The token is
an environment variable so the API it guards cannot change it.
"""
from __future__ import annotations

import hmac
import os
from typing import Optional

from fastapi import Header, HTTPException


def _token() -> str:
    return (os.environ.get("VAULT_ADMIN_TOKEN") or "").strip()


def required() -> bool:
    return bool(_token())


def require_admin(x_vault_token: Optional[str] = Header(default=None)) -> None:
    expected = _token()
    if not expected:
        return
    if not x_vault_token or not hmac.compare_digest(x_vault_token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401,
                            detail="This vault action needs the vault admin token (Settings → Vault → Unlock).")
