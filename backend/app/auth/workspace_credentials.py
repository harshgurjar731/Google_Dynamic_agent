"""Check, fingerprint, mask and encrypt workspace Google credentials.

A workspace credential is either a service-account key JSON or a service-account
email used through impersonation (08_google_cloud/06 "Credential model"); the
Default workspace uses ``key_source=platform``. Parsing and the Google calls live in
``providers.google.credentials`` (the only place that imports Google SDKs); this module
keeps the auth-facing names: ``normalise``, ``fingerprint``, ``hint``, ``verify``,
``same_workspace``, ``encrypt``, ``decrypt`` and ``KeyCheck``.

"Verified" means the credential can refresh a token and list Vertex models in its
project (12 s); it does not prove every API is enabled (``scripts/verify_google_setup.py``
checks those).
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any, List, Optional

from app.vault import crypto

logger = logging.getLogger(__name__)

VERIFY_TIMEOUT_SECONDS = 12
MSG_NOT_A_KEY = ("That does not look like a Google service-account key (paste the JSON key file, "
                 "or a service-account email).")


@dataclass
class KeyCheck:
    ok: bool
    status: str  # valid | invalid | rate_limited | error | unreachable
    message: str
    models: List[str] = field(default_factory=list)


def _creds():
    from app.providers.google import credentials

    return credentials


def normalise(text: Any) -> str:
    """Strip whitespace and quotes; a JSON key is re-serialised compactly with sorted keys."""
    s = _creds()._clean(text)
    try:
        info = json.loads(s)
    except (TypeError, ValueError):
        return s
    if isinstance(info, dict):
        return json.dumps(info, sort_keys=True, separators=(",", ":"))
    return s


def fingerprint(text: Any) -> str:
    """sha256 of ``client_email|private_key_id`` (key) or of the email (impersonation)."""
    s = normalise(text)
    fp = _creds().fingerprint_of(s)
    return fp or hashlib.sha256(s.encode("utf-8")).hexdigest()


def hint(text: Any) -> str:
    s = normalise(text)
    try:
        info = json.loads(s)
    except (TypeError, ValueError):
        info = None
    if isinstance(info, dict) and info.get("client_email"):
        local = str(info["client_email"]).split("@", 1)[0]
        pkid = str(info.get("private_key_id") or "")
        return f"{local}@…  ••••{pkid[-4:]}" if pkid else f"{local}@…"
    if "@" in s:
        local, domain = s.split("@", 1)
        masked = local[:4] + "•" * max(0, len(local) - 4)
        return f"{masked}@{domain}"
    return "••••" + s[-4:] if len(s) >= 8 else "••••"


def verify(text: Any) -> KeyCheck:
    """Refresh a token and list Vertex models in the credential's project. Never raises."""
    s = normalise(text)
    creds = _creds()
    if creds.kind_of(s) not in ("key", "email"):
        return KeyCheck(False, "invalid", MSG_NOT_A_KEY)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        result = pool.submit(creds.verify, s).result(timeout=VERIFY_TIMEOUT_SECONDS)
    except concurrent.futures.TimeoutError:
        return KeyCheck(False, "unreachable", "Google Cloud did not answer within 12 seconds; try again.")
    except Exception as exc:  # noqa: BLE001
        logger.info("credential check failed: %s", type(exc).__name__)
        return KeyCheck(False, "error", "The credentials could not be checked.")
    finally:
        pool.shutdown(wait=False)
    return KeyCheck(result.ok, result.status, result.message, list(result.models or []))


def same_workspace(old: Any, new: Any) -> Optional[bool]:
    """True for the same ``project_id``, False when they differ, None when either cannot be read."""
    if not old or not new:
        return None
    return _creds().same_project(normalise(old), normalise(new))


def encrypt(text: str, workspace_id: str, version: int = 1) -> str:
    return crypto.encrypt(normalise(text), f"workspace-key:{workspace_id}", version)


def decrypt(ciphertext: str, workspace_id: str) -> str:
    return crypto.decrypt(ciphertext, f"workspace-key:{workspace_id}")
