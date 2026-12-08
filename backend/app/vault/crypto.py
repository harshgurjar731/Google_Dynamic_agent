"""At-rest encryption of vault values (and workspace Google credentials) with Fernet.

Master keys come from ``VAULT_MASTER_KEYS`` (comma-separated, newest first), else from
``backend/vault_key.secret``, else a key is generated into that file. Every ciphertext
is bound to its entry id, so copying ciphertext between rows gives an error instead of
leaking another entry's value.

Rotation: put the new key first in ``VAULT_MASTER_KEYS`` and keep the old one after it,
restart, run "Re-encrypt with the newest key" (``store.rotate_master_key``), then remove
the old key. Losing every key makes stored values unreadable; they must be entered again.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

logger = logging.getLogger(__name__)

KEY_FILE = Path(__file__).resolve().parents[2] / "vault_key.secret"

MSG_UNREADABLE = ("The value could not be decrypted — the vault key changed or the entry was altered. "
                  "Enter the value again.")
MSG_WRONG_ENTRY = "The stored value belongs to a different entry; it was not used."
MSG_NO_KEY = "The value could not be decrypted with any configured key."


class VaultCryptoError(Exception):
    pass


@lru_cache(maxsize=1)
def _keys() -> Tuple[Tuple[bytes, ...], str]:
    raw = (os.environ.get("VAULT_MASTER_KEYS") or "").strip()
    if raw:
        keys = []
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            Fernet(part.encode("ascii"))  # a malformed key fails at start-up
            keys.append(part.encode("ascii"))
        if keys:
            return tuple(keys), "env"
    if KEY_FILE.exists():
        text = KEY_FILE.read_text(encoding="utf-8").strip()
        keys = [k.strip().encode("ascii") for k in text.replace("\n", ",").split(",") if k.strip()]
        for k in keys:
            Fernet(k)
        if keys:
            return tuple(keys), "file"
    key = Fernet.generate_key()
    KEY_FILE.write_text(key.decode("ascii") + "\n", encoding="utf-8")
    try:
        os.chmod(KEY_FILE, 0o600)
    except OSError:
        pass
    logger.warning("Generated a new vault master key in %s (set VAULT_MASTER_KEYS to manage it yourself)", KEY_FILE)
    return (key,), "generated"


@lru_cache(maxsize=1)
def _fernet() -> MultiFernet:
    return MultiFernet([Fernet(k) for k in _keys()[0]])


def reset() -> None:
    _keys.cache_clear()
    _fernet.cache_clear()


def key_id(key: bytes) -> str:
    if isinstance(key, str):
        key = key.encode("ascii")
    return hashlib.sha256(key).hexdigest()[:12]


def primary_key_id() -> str:
    return key_id(_keys()[0][0])


def key_status() -> Dict[str, Any]:
    keys, source = _keys()
    return {"source": source, "primary_key_id": key_id(keys[0]), "key_ids": [key_id(k) for k in keys],
            "key_file": str(KEY_FILE) if source in ("file", "generated") else None}


def encrypt(value: str, entry_id: str, version: int = 1) -> str:
    payload = json.dumps({"v": value, "id": entry_id, "n": version}, separators=(",", ":"))
    return _fernet().encrypt(payload.encode("utf-8")).decode("ascii")


def decrypt(token: str, entry_id: str) -> str:
    try:
        raw = _fernet().decrypt((token or "").encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except (InvalidToken, ValueError, TypeError) as exc:
        raise VaultCryptoError(MSG_UNREADABLE) from exc
    if not isinstance(data, dict) or data.get("id") != entry_id:
        raise VaultCryptoError(MSG_WRONG_ENTRY)
    return data.get("v")


def rotate(token: str) -> str:
    try:
        return _fernet().rotate((token or "").encode("ascii")).decode("ascii")
    except (InvalidToken, ValueError, TypeError) as exc:
        raise VaultCryptoError(MSG_NO_KEY) from exc


def token_key_id(token: str) -> Optional[str]:
    data = (token or "").encode("ascii", "ignore")
    for k in _keys()[0]:
        try:
            Fernet(k).decrypt(data)
            return key_id(k)
        except (InvalidToken, ValueError, TypeError):
            continue
    return None


def generate_key() -> str:
    return Fernet.generate_key().decode("ascii")
