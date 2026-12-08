"""Password hashing (argon2id), the password policy and one-time tokens.

The policy follows NIST 800-63B: a minimum length and a blocklist, no composition
rules. Verifying against a dummy hash when an account does not exist makes a wrong
email take as long as a wrong password, so response times do not reveal accounts.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(24))

MIN_USER_LENGTH = 10
MIN_ADMIN_LENGTH = 12
MAX_LENGTH = 128

_COMMON = {
    "password", "password1", "password123", "passw0rd", "123456", "12345678", "123456789", "1234567890",
    "qwerty", "qwerty123", "qwertyuiop", "letmein", "welcome", "welcome1", "admin", "administrator",
    "iloveyou", "monkey", "dragon", "football", "baseball", "abc123", "abcdefgh", "trustno1",
    "changeme", "google", "gemini", "secret", "sunshine", "princess",
}
_GENERIC_NAME_WORDS = {"admin", "platform", "user", "team", "test", "account", "service"}


class PasswordPolicyError(ValueError):
    pass


def check_policy(password: str, email: Optional[str] = None, name: Optional[str] = None, admin: bool = False) -> None:
    pw = password or ""
    minimum = MIN_ADMIN_LENGTH if admin else MIN_USER_LENGTH
    if len(pw) < minimum:
        raise PasswordPolicyError(f"Use at least {minimum} characters.")
    if len(pw) > MAX_LENGTH:
        raise PasswordPolicyError(f"Use at most {MAX_LENGTH} characters.")
    lower = pw.lower()
    if lower in _COMMON or lower.rstrip("!1") in _COMMON or len(set(pw)) < 4:
        raise PasswordPolicyError("This password is too common or too simple. Choose another.")
    local = (email or "").split("@", 1)[0].lower()
    if len(local) >= 4 and local in lower:
        raise PasswordPolicyError("The password must not contain your email address.")
    for word in re.split(r"[^\w]+", (name or "").lower()):
        if len(word) >= 4 and word not in _GENERIC_NAME_WORDS and word in lower:
            raise PasswordPolicyError("The password must not contain your name.")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored: Optional[str], password: str) -> bool:
    """Never raises. With no stored hash, the dummy hash is verified so timing is equal."""
    try:
        if not stored:
            try:
                _hasher.verify(_DUMMY_HASH, password or "")
            except Exception:  # noqa: BLE001
                pass
            return False
        return _hasher.verify(stored, password or "")
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
    except Exception:  # noqa: BLE001
        return False


def needs_rehash(stored: str) -> bool:
    try:
        return _hasher.check_needs_rehash(stored)
    except Exception:  # noqa: BLE001
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def same(a: Optional[str], b: Optional[str]) -> bool:
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))
