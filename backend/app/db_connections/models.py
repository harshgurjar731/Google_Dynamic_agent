"""Database connections and database query activities (both workspace-scoped).

No relationships or foreign keys: queries reference connections by name so a
deployment package can import them in any order. A password or URL is never
stored; ``secret_name`` names the vault entry.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String, Text

from app.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class DatabaseConnection(Base):
    __tablename__ = "database_connections"

    id = Column(Integer, primary_key=True, autoincrement=True)
    workspace_id = Column(String, index=True)
    name = Column(String, unique=True, nullable=False)  # UPPER_SNAKE
    label = Column(String, default="")
    engine = Column(String, nullable=False)  # postgresql | mysql | mariadb | mssql | sqlite
    host = Column(String, default="")
    port = Column(Integer, nullable=True)
    database = Column(String, default="")
    username = Column(String, default="")
    schema_name = Column(String, default="")
    ssl_mode = Column(String, default="")
    options = Column(Text, default="{}")  # JSON
    access = Column(String, default="read_only")  # read_only | read_write
    secret_name = Column(String, nullable=True)
    allowed_tables = Column(Text, default="[]")  # JSON
    schema_snapshot = Column(Text, default="{}")  # JSON, refreshed on each successful test
    status = Column(String, default="untested")
    last_error = Column(Text, nullable=True)
    last_tested_at = Column(DateTime, nullable=True)
    server_version = Column(String, nullable=True)
    origin = Column(String, default="user")
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class DatabaseQuery(Base):
    __tablename__ = "database_queries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    workspace_id = Column(String, index=True)
    name = Column(String, unique=True, nullable=False)  # dbq_…
    description = Column(Text, default="")
    connection_name = Column(String, nullable=False)
    sql = Column(Text, nullable=False)
    mode = Column(String, default="read")  # read | write
    input_schema = Column(Text, default="{}")
    output_schema = Column(Text, default="{}")
    returns = Column(String, default="many")  # one | many
    param_map = Column(Text, default="{}")  # statement param -> dot path into step arguments
    output_path = Column(String, default="")
    max_rows = Column(Integer, default=500)
    workflow_name = Column(String, nullable=True)
    capability_id = Column(String, nullable=True)
    version = Column(Integer, default=1)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
