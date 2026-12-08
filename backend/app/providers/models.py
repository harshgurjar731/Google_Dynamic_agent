"""SQLAlchemy models for the platform's own provider state.

Agents, conversations, libraries, connectors, OAuth states and the workflow
registry, exactly as 08_google_cloud/08_data_model.md lists them. Every table has
an indexed ``workspace_id`` and is registered with ``auth/scoping.py`` by
``providers/schema.py``. Ids are a prefix + lower-case ULID, so they sort by
creation time.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from ulid import ULID

from app.database import Base


def new_id(prefix: str) -> str:
    return f"{prefix}_{str(ULID()).lower()}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- agents
class ProviderAgent(Base):
    __tablename__ = "provider_agents"
    __table_args__ = (Index("ix_provider_agents_ws_created", "workspace_id", "created_at"),)

    id = Column(String, primary_key=True, default=lambda: new_id("ag"))
    workspace_id = Column(String, index=True)
    name = Column(String, index=True, nullable=False)
    description = Column(Text, default="")
    model = Column(String, nullable=True)
    instructions = Column(Text, default="")
    tools = Column(JSON, default=list)
    completion_args = Column(JSON, default=dict)
    guardrails = Column(JSON, default=list)
    handoffs = Column(JSON, default=list)
    metadata_ = Column("metadata", JSON, default=dict)
    version = Column(Integer, default=0)
    deployment_chat = Column(Boolean, default=False)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
    deleted_at = Column(DateTime, nullable=True)


class ProviderAgentVersion(Base):
    __tablename__ = "provider_agent_versions"
    __table_args__ = (UniqueConstraint("agent_id", "version", name="uq_provider_agent_version"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    workspace_id = Column(String, index=True)
    agent_id = Column(String, index=True, nullable=False)
    version = Column(Integer, nullable=False)
    snapshot = Column(JSON, nullable=False)
    created_at = Column(DateTime, default=_now)


# --------------------------------------------------------------------------- conversations
class ProviderConversation(Base):
    __tablename__ = "provider_conversations"

    id = Column(String, primary_key=True, default=lambda: new_id("conv"))
    workspace_id = Column(String, index=True)
    agent_id = Column(String, nullable=True, index=True)
    model = Column(String, nullable=True)
    name = Column(String, default="")
    instructions = Column(Text, nullable=True)
    tools = Column(JSON, nullable=True)
    completion_args = Column(JSON, nullable=True)
    metadata_ = Column("metadata", JSON, default=dict)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class ProviderConversationEntry(Base):
    __tablename__ = "provider_conversation_entries"
    __table_args__ = (UniqueConstraint("conversation_id", "seq", name="uq_provider_conv_entry_seq"),)

    id = Column(String, primary_key=True, default=lambda: new_id("entry"))
    workspace_id = Column(String, index=True)
    conversation_id = Column(String, index=True, nullable=False)
    seq = Column(Integer, nullable=False)
    # message.input | message.output | function.call | function.result | tool.execution | agent.handoff
    type = Column(String, nullable=False)
    role = Column(String, nullable=True)
    agent_id = Column(String, nullable=True)
    model = Column(String, nullable=True)
    content = Column(JSON, nullable=True)
    tool_call_id = Column(String, nullable=True)
    name = Column(String, nullable=True)
    arguments = Column(JSON, nullable=True)
    result = Column(JSON, nullable=True)
    usage = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=_now)


# --------------------------------------------------------------------------- libraries
class ProviderLibrary(Base):
    __tablename__ = "provider_libraries"

    id = Column(String, primary_key=True, default=lambda: new_id("lib"))
    workspace_id = Column(String, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, default="")
    rag_corpus = Column(String, nullable=True)  # full resource name
    project = Column(String, nullable=True)
    location = Column(String, nullable=True)
    embedding_model = Column(String, nullable=True)
    document_count = Column(Integer, default=0)
    total_size = Column(Integer, default=0)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class ProviderLibraryDocument(Base):
    __tablename__ = "provider_library_documents"

    id = Column(String, primary_key=True, default=lambda: new_id("doc"))
    library_id = Column(String, index=True, nullable=False)
    workspace_id = Column(String, index=True)
    filename = Column(String, nullable=False)
    mime_type = Column(String, nullable=True)
    size = Column(Integer, default=0)
    source_url = Column(String, nullable=True)
    gcs_uri = Column(String, nullable=True)
    text_gcs_uri = Column(String, nullable=True)
    rag_file = Column(String, nullable=True)
    processing_status = Column(String, default="Running")  # Running | Completed | Failed
    error = Column(Text, nullable=True)
    pages = Column(Integer, nullable=True)
    char_count = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


# --------------------------------------------------------------------------- connectors
class ProviderConnector(Base):
    __tablename__ = "provider_connectors"
    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_provider_connector_name"),)

    id = Column(String, primary_key=True, default=lambda: new_id("conn"))
    workspace_id = Column(String, index=True)
    name = Column(String, nullable=False)
    title = Column(String, default="")
    description = Column(Text, default="")
    server = Column(String, nullable=True)  # MCP URL
    protocol = Column(String, default="mcp")
    icon_url = Column(String, nullable=True)
    system_prompt = Column(Text, nullable=True)
    visibility = Column(String, default="shared_org")
    auth_type = Column(String, default="none")  # none | api_key | oauth2
    oauth = Column(JSON, nullable=True)
    headers_ref = Column(String, nullable=True)
    is_directory = Column(Boolean, default=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    modified_at = Column(DateTime, default=_now, onupdate=_now)


class ProviderConnectorCredential(Base):
    __tablename__ = "provider_connector_credentials"
    __table_args__ = (
        UniqueConstraint("connector_id", "scope", "owner_id", "name", name="uq_provider_conn_cred"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    workspace_id = Column(String, index=True)
    connector_id = Column(String, index=True, nullable=False)
    scope = Column(String, nullable=False)  # organization | workspace | user
    owner_id = Column(String, nullable=False)
    name = Column(String, default="default", nullable=False)
    vault_ref = Column(String, nullable=False)
    is_default = Column(Boolean, default=False)
    created_at = Column(DateTime, default=_now)


class ProviderConnectorActivation(Base):
    __tablename__ = "provider_connector_activations"
    __table_args__ = (
        UniqueConstraint("connector_id", "scope", "owner_id", name="uq_provider_conn_activation"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    workspace_id = Column(String, index=True)
    connector_id = Column(String, index=True, nullable=False)
    scope = Column(String, nullable=False)
    owner_id = Column(String, nullable=False)
    active = Column(Boolean, default=True)
    tool_configuration = Column(JSON, nullable=True)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class ProviderOAuthState(Base):
    __tablename__ = "provider_oauth_states"

    state = Column(String, primary_key=True)
    workspace_id = Column(String, index=True)
    connector_id = Column(String, nullable=False)
    scope = Column(String, nullable=False)
    owner_id = Column(String, nullable=False)
    credentials_name = Column(String, default="default")
    code_verifier = Column(String, nullable=False)
    redirect_after = Column(String, nullable=True)
    expires_at = Column(DateTime, nullable=False)  # created + 10 min


# --------------------------------------------------------------------------- workflow registry
class WorkflowRegistry(Base):
    __tablename__ = "workflow_registry"
    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_workflow_registry_name"),)

    workflow_id = Column(String, primary_key=True, default=lambda: new_id("wf"))
    workspace_id = Column(String, index=True)
    name = Column(String, nullable=False)  # the Temporal workflow type
    display_name = Column(String, default="")
    description = Column(Text, default="")
    available_in_chat_assistant = Column(Boolean, default=False)
    task_queue = Column(String, nullable=True)
    version = Column(Integer, default=0)
    module_sha256 = Column(String, nullable=True)
    archived = Column(Boolean, default=False)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


SCOPED_MODELS = (
    ProviderAgent,
    ProviderAgentVersion,
    ProviderConversation,
    ProviderConversationEntry,
    ProviderLibrary,
    ProviderLibraryDocument,
    ProviderConnector,
    ProviderConnectorCredential,
    ProviderConnectorActivation,
    ProviderOAuthState,
    WorkflowRegistry,
)
