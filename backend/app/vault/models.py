"""Vault tables: entries, previous value versions kept for rollback, and the audit log.

``name`` is unique across the whole table, not per workspace. ``vault_secret_versions``
is not workspace-scoped; it is reached only through its parent entry.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, Column, DateTime, Integer, String, Text

from app.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class VaultSecret(Base):
    __tablename__ = "vault_secrets"

    id = Column(String, primary_key=True, default=lambda: uuid.uuid4().hex)
    workspace_id = Column(String, index=True)
    name = Column(String, unique=True, index=True, nullable=False)  # kwargs["_secrets"][NAME]
    label = Column(String, default="")
    # api_key | token | password | username | url | connection_string | client_id |
    # client_secret | certificate | config | other
    kind = Column(String, default="api_key")
    service = Column(String, default="")
    description = Column(Text, default="")
    sensitive = Column(Boolean, default=True)
    tags = Column(JSON, default=list)
    allowed_consumers = Column(JSON, default=list)  # [] = any consumer
    ciphertext = Column(Text, nullable=True)
    key_id = Column(String, nullable=True)
    hint = Column(String, nullable=True)
    version = Column(Integer, default=1)
    disabled = Column(Boolean, default=False)
    expires_at = Column(DateTime, nullable=True)
    value_changed_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    last_used_by = Column(String, nullable=True)
    use_count = Column(Integer, default=0)
    origin = Column(String, default="settings")  # settings | build | connector | import
    origin_ref = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class VaultSecretVersion(Base):
    __tablename__ = "vault_secret_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    secret_id = Column(String, index=True, nullable=False)
    version = Column(Integer, nullable=False)
    ciphertext = Column(Text, nullable=False)
    key_id = Column(String, nullable=True)
    hint = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)


class VaultAuditEvent(Base):
    __tablename__ = "vault_audit"

    id = Column(Integer, primary_key=True, autoincrement=True)
    workspace_id = Column(String, index=True)
    at = Column(DateTime, default=_now, index=True)
    # create | update | set_value | rollback | reveal | delete | use | denied | missing | rotate_key | bind
    action = Column(String, nullable=False)
    secret_id = Column(String, nullable=True)
    secret_name = Column(String, nullable=True)
    actor = Column(String, default="user")
    consumer = Column(String, nullable=True)
    outcome = Column(String, default="ok")  # ok | denied | error
    detail = Column(Text, nullable=True)
