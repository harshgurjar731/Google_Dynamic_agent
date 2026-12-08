"""SQLAlchemy models for user-configured remote deployment targets ("remote servers"),
each push of a tool or workflow to one, and shared provider logins.

- ``remote_servers``: a target with a purpose (``tool`` | ``workflow``) and a provider
  (how the backend talks to it). ``url`` is the display address; ``config`` holds the
  real non-secret settings (JSON) and ``secrets`` the Fernet-encrypted JSON.
- ``remote_deployments``: one deployment attempt with its status and log.
- ``remote_provider_accounts``: a remembered provider CLI login (e.g. Brev). No
  ``workspace_id``: the CLI session lives on the backend host, so it is shared.
"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, func

from app.database import Base


class RemoteServer(Base):
    __tablename__ = "remote_servers"

    workspace_id = Column(String, index=True, nullable=True)
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    url = Column(String, nullable=False)
    description = Column(Text, default="")
    purpose = Column(String, default="tool")
    provider = Column(String, default="mcp_code_endpoint")
    config = Column(Text, nullable=True)
    secrets = Column(Text, nullable=True)
    last_status = Column(String, nullable=True)  # healthy | degraded | unreachable
    last_check = Column(Text, nullable=True)
    last_checked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, nullable=True, onupdate=func.now())


class RemoteDeployment(Base):
    __tablename__ = "remote_deployments"

    workspace_id = Column(String, index=True, nullable=True)
    id = Column(Integer, primary_key=True, index=True)
    server_id = Column(Integer, ForeignKey("remote_servers.id", ondelete="CASCADE"), index=True, nullable=False)
    kind = Column(String, nullable=False)  # tool | workflow | provision
    target = Column(String, nullable=False)
    status = Column(String, default="queued")  # queued | running | succeeded | failed
    options = Column(Text, nullable=True)
    log = Column(Text, default="")
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    finished_at = Column(DateTime, nullable=True)


class ProviderAccount(Base):
    __tablename__ = "remote_provider_accounts"

    provider = Column(String, primary_key=True)
    secrets = Column(Text, nullable=True)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
