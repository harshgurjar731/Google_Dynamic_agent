"""At-rest Fernet encryption for remote-server and provider-account credentials.

Key source, in order: ``REMOTE_SERVER_SECRET_KEY`` (a Fernet key, read from the
environment, not settings), else ``backend/remote_servers_key.secret``, else a new
key written there (chmod 600). Losing the key makes every stored credential
unreadable; the file is ignored by git (``*.secret``) and excluded from packages.
The key is cached per process, so changing it needs a restart.
"""
from __future__ import annotations

import functools
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_KEY_FILE = Path(__file__).resolve().parents[2] / "remote_servers_key.secret"


@functools.lru_cache(maxsize=1)
def _fernet():
    from cryptography.fernet import Fernet

    env = (os.environ.get("REMOTE_SERVER_SECRET_KEY") or "").strip()
    if env:
        return Fernet(env.encode())
    if _KEY_FILE.exists():
        return Fernet(_KEY_FILE.read_bytes().strip())
    key = Fernet.generate_key()
    _KEY_FILE.write_bytes(key)
    try:
        os.chmod(_KEY_FILE, 0o600)
    except OSError:
        pass
    logger.info("Generated remote-server secret key at %s", _KEY_FILE)
    return Fernet(key)


def encrypt(values: Optional[Dict[str, Any]]) -> Optional[str]:
    clean = {k: v for k, v in (values or {}).items() if v is not None and v != ""}
    if not clean:
        return None
    return _fernet().encrypt(json.dumps(clean).encode("utf-8")).decode("ascii")


def decrypt(blob: Optional[str]) -> Dict[str, Any]:
    if not blob:
        return {}
    from cryptography.fernet import InvalidToken

    try:
        return json.loads(_fernet().decrypt(blob.encode("ascii")).decode("utf-8"))
    except (InvalidToken, ValueError):
        logger.warning("Could not decrypt remote-server secrets (key changed?)")
        return {}
