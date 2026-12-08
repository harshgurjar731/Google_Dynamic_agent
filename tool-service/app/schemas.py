"""Pydantic request and response schemas of the Tool Service API.

Vault handshake: with ``vault=True``, a version that declares secrets the caller has
not looked up (``secret_names``) and that the environment cannot supply is answered
428 with the names it needs. The caller resolves exactly those and calls again; the
``secrets`` it sends win over the environment.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_API_DETAILS = "No external API. This is a pure computation using the standard library."


class SynthesizeRequest(BaseModel):
    """SynthesisSpec v2. v1 callers (parameters, required, prose expected_output_shape) still work."""

    name: str
    description: str = ""
    purpose: Literal["tool", "activity"] = "tool"
    kind: Optional[Literal["pure", "http"]] = None  # inferred from api_details when omitted
    parameters: Dict[str, Any] = Field(default_factory=dict)
    input_schema: Optional[Dict[str, Any]] = None  # wins over parameters
    required: List[str] = Field(default_factory=list)
    output_schema: Optional[Dict[str, Any]] = None
    examples: List[Dict[str, Any]] = Field(default_factory=list)  # {input, output, note}
    api_details: str = DEFAULT_API_DETAILS
    expected_output_shape: Optional[Any] = None
    secrets: List[str] = Field(default_factory=list)
    side_effects: Literal["none", "read-only", "write", "delete"] = "none"
    http_fixtures: List[Dict[str, Any]] = Field(default_factory=list)
    origin: Literal["chat", "workflow", "explicit", "runtime", "import"] = "explicit"
    # Declared so model_dump() keeps a rebuild's failure, comments and regression cases.
    feedback: Optional[Any] = None
    regression_inputs: List[Dict[str, Any]] = Field(default_factory=list)
    industry_knowledge: Optional[Any] = None


class SynthesizeResponse(BaseModel):
    status: str
    tool_name: str
    message: str = ""
    purpose: str = "tool"
    tool_id: Optional[int] = None
    version: Optional[str] = None
    job_id: Optional[str] = None
    issues: List[Any] = Field(default_factory=list)
    warnings: List[Any] = Field(default_factory=list)
    review_required: bool = False
    fault: Optional[str] = None
    input_schema: Optional[Dict[str, Any]] = None
    output_schema: Optional[Dict[str, Any]] = None
    report: Optional[Dict[str, Any]] = None


class JobResponse(BaseModel):
    job_id: str
    status: str
    tool_name: str
    purpose: str = "tool"
    joined_existing: bool = False
    result: Optional[Dict[str, Any]] = None
    events: List[Dict[str, Any]] = Field(default_factory=list)


class ExecuteRequest(BaseModel):
    arguments: Dict[str, Any] = Field(default_factory=dict)
    version: Optional[int] = None  # pin
    vault: bool = False
    secrets: Dict[str, str] = Field(default_factory=dict)
    secret_names: List[str] = Field(default_factory=list)


class ExecuteResponse(BaseModel):
    result: Any = None
    tool_name: str
    version: Optional[int] = None


class ToolResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    hash: str
    version: str = "1.0.0"
    version_no: int = 1
    is_active: bool = False
    schema: Dict[str, Any] = Field(default_factory=dict)  # noqa: A003
    output_schema: Optional[Dict[str, Any]] = None
    status: str
    source_code: str = ""
    sandbox_output: Optional[str] = None
    created_at: Optional[datetime] = None
    mcp_published: bool = False
    mcp_server_name: Optional[str] = None
    purpose: str = "tool"
    kind: str = "pure"
    side_effects: str = "none"
    review_required: bool = False
    spec: Optional[Dict[str, Any]] = None
    report: Optional[Dict[str, Any]] = None
    secrets: List[str] = Field(default_factory=list)  # also in listings


class ToolListResponse(BaseModel):
    tools: List[ToolResponse] = Field(default_factory=list)
    count: int = 0


class ApproveRejectResponse(BaseModel):
    status: str
    tool_name: str
    message: str = ""


class ToolUpdateRequest(BaseModel):
    """Saved as a new version."""

    source_code: str
    description: Optional[str] = None
    purpose: Optional[Literal["tool", "activity"]] = None


class ToolImportRequest(BaseModel):
    """Installs known-good code without synthesis; version_no keeps a pinned number."""

    name: str
    schema: Dict[str, Any] = Field(default_factory=dict)  # noqa: A003
    source_code: str
    hash: Optional[str] = None
    version: str = "1.0.0"
    purpose: Literal["tool", "activity"] = "tool"
    version_no: Optional[int] = None
