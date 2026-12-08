"""SQLAlchemy auth tables. All names start with ``auth_``; none is workspace-scoped.

Tokens and session ids are stored only as sha256 hashes; the raw token is given to
the browser once. Users who ever signed in are anonymised rather than deleted.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from app.database import Base


def _uuid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Workspace(Base):
    __tablename__ = "auth_workspaces"

    id = Column(String, primary_key=True, default=_uuid)
    name = Column(String, unique=True, nullable=False)
    description = Column(Text, default="")
    key_source = Column(String, default="stored")  # platform | stored
    key_ciphertext = Column(Text, nullable=True)
    key_version = Column(Integer, default=1)
    key_fingerprint = Column(String, index=True, nullable=True)
    key_hint = Column(String, nullable=True)
    key_status = Column(String, default="unchecked")  # valid | invalid | unchecked
    key_checked_at = Column(DateTime, nullable=True)
    key_error = Column(Text, nullable=True)
    key_rotated_at = Column(DateTime, nullable=True)
    is_default = Column(Boolean, default=False)
    disabled = Column(Boolean, default=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class Role(Base):
    __tablename__ = "auth_roles"

    id = Column(String, primary_key=True, default=_uuid)
    name = Column(String, unique=True, nullable=False)
    description = Column(Text, default="")
    permissions = Column(Text, default="[]")  # JSON list
    system_key = Column(String, unique=True, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class User(Base):
    __tablename__ = "auth_users"

    id = Column(String, primary_key=True, default=_uuid)
    email = Column(String, unique=True, index=True, nullable=False)  # lower-cased
    name = Column(String, default="")
    password_hash = Column(String, nullable=True)
    status = Column(String, default="invited")  # invited | active | disabled | deleted
    must_change_password = Column(Boolean, default=False)
    failed_logins = Column(Integer, default=0)
    locked_until = Column(DateTime, nullable=True)
    last_login_at = Column(DateTime, nullable=True)
    password_changed_at = Column(DateTime, nullable=True)
    last_workspace_id = Column(String, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
    deleted_at = Column(DateTime, nullable=True)


class Membership(Base):
    __tablename__ = "auth_memberships"
    __table_args__ = (UniqueConstraint("user_id", "workspace_id", name="uq_membership"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    role_id = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)


class Admin(Base):
    __tablename__ = "auth_admins"

    id = Column(String, primary_key=True, default=_uuid)
    email = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, default="")
    password_hash = Column(String, nullable=True)
    status = Column(String, default="active")  # invited | active | disabled
    must_change_password = Column(Boolean, default=False)
    failed_logins = Column(Integer, default=0)
    locked_until = Column(DateTime, nullable=True)
    last_login_at = Column(DateTime, nullable=True)
    password_changed_at = Column(DateTime, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id = Column(String, primary_key=True)  # sha256(token)
    public_id = Column(String, unique=True, nullable=False)
    kind = Column(String, nullable=False)  # user | admin
    subject_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    last_seen_at = Column(DateTime, default=_now)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    ip = Column(String, nullable=True)
    user_agent = Column(String, nullable=True)


class AuthToken(Base):
    __tablename__ = "auth_tokens"

    id = Column(String, primary_key=True)  # sha256(token)
    kind = Column(String, nullable=False)  # invite | reset
    subject_kind = Column(String, nullable=False)  # user | admin
    subject_id = Column(String, nullable=False, index=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)


class AuditEvent(Base):
    __tablename__ = "auth_audit"

    id = Column(Integer, primary_key=True, autoincrement=True)
    at = Column(DateTime, default=_now, index=True)
    actor_kind = Column(String, nullable=True)
    actor_id = Column(String, nullable=True)
    actor_email = Column(String, nullable=True)
    action = Column(String, index=True, nullable=False)
    target_type = Column(String, nullable=True)
    target_id = Column(String, nullable=True)
    workspace_id = Column(String, nullable=True)
    outcome = Column(String, default="ok")  # ok | denied | failed
    detail = Column(JSON, nullable=True)
    ip = Column(String, nullable=True)
