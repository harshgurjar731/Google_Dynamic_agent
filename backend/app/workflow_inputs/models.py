"""Where document (file) workflow inputs live in RAG libraries.

``workflow_input_libraries``: one library per (workflow, input field), plus the agents
it is attached to. ``workflow_input_documents``: every document uploaded through a
run form. Recordings have no library (``library_id = ""``, ``document_id =
"upload:<upload_id>"``). Additive tables, created by ``create_all``; not
workspace-scoped.
"""
from __future__ import annotations

from sqlalchemy import Column, DateTime, Integer, String, Text, UniqueConstraint, func

from app.database import Base


class WorkflowInputLibrary(Base):
    __tablename__ = "workflow_input_libraries"
    __table_args__ = (UniqueConstraint("workflow_name", "field", name="uq_workflow_input_library"),)

    id = Column(Integer, primary_key=True)
    workflow_name = Column(String, nullable=False, index=True)
    field = Column(String, nullable=False)
    library_id = Column(String, nullable=False, index=True)
    agent_ids = Column(Text, nullable=True)  # JSON list
    created_at = Column(DateTime, server_default=func.now())


class WorkflowInputDocument(Base):
    __tablename__ = "workflow_input_documents"

    id = Column(Integer, primary_key=True)
    workflow_name = Column(String, nullable=False, index=True)
    field = Column(String, nullable=False)
    library_id = Column(String, nullable=False, index=True)
    document_id = Column(String, nullable=False, unique=True)
    filename = Column(String, nullable=False)
    mime = Column(String, nullable=True)
    size = Column(Integer, nullable=True)
    chars = Column(Integer, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
