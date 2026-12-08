"""Pydantic models of the workflow engine: the platform's workflow-executions contract.

The workflow definition (a DAG of steps) is the single source of truth; runs and
step results, request/response schemas, builder catalog types, validation types
and deployment-manifest types are declared here. Executions report ``source``
``temporal`` (run on the self-hosted Temporal cluster) or ``local`` (the in-process
fallback engine).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field


class StepType(str, Enum):
    AGENT = "agent"
    TOOL = "tool"
    CONNECTOR = "connector"
    CONDITION = "condition"
    TRANSFORM = "transform"
    HUMAN_REVIEW = "human_review"


class WorkflowStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TERMINATED = "TERMINATED"
    TIMED_OUT = "TIMED_OUT"
    CONTINUED_AS_NEW = "CONTINUED_AS_NEW"


class WorkflowSource(str, Enum):
    PLANNER = "planner"
    BUILDER = "builder"


class NodeLayout(BaseModel):
    """Presentational only."""

    x: float = 0
    y: float = 0


class WorkflowStep(BaseModel):
    id: str
    type: StepType
    tier: Optional[str] = None
    # agent: agent_id, query_template | model + instructions
    # tool: tool_name, arguments | arguments_template, tool_version, code_requirement
    # connector: connector_id, connector_name, tool_name, arguments, credentials_name
    # condition: expression, true_step, false_step
    # transform: transform_code
    config: Dict[str, Any] = Field(default_factory=dict)
    next_steps: List[str] = Field(default_factory=list)
    description: Optional[str] = None
    parallel_group: Optional[str] = None


class RuleRef(BaseModel):
    rule_id: str
    source: Literal["user", "ai"] = "user"
    reason: Optional[str] = None


class WorkflowDefinition(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    id: Optional[str] = None
    name: str
    description: str = ""
    steps: List[WorkflowStep] = Field(default_factory=list)
    entry_step: Optional[str] = None
    input_schema: List[Dict[str, Any]] = Field(default_factory=list)
    variables: Dict[str, Any] = Field(default_factory=dict)
    is_deployed: bool = False
    archived: bool = False
    source: WorkflowSource = WorkflowSource.PLANNER
    ui_layout: Dict[str, NodeLayout] = Field(default_factory=dict)
    published_hash: Optional[str] = None
    rules: List[RuleRef] = Field(default_factory=list)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    def semantic_hash(self) -> str:
        """sha256 of what the workflow does (excludes layout, id and publish flags)."""
        payload: Dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "steps": [s.model_dump(mode="json") for s in self.steps],
            "entry_step": self.entry_step,
            "input_schema": self.input_schema,
            "variables": self.variables,
        }
        if self.rules:
            payload["rules"] = sorted(r.rule_id for r in self.rules)
        raw = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_unpublished_changes(self) -> bool:
        return bool(self.published_hash) and self.published_hash != self.semantic_hash()


class StepResult(BaseModel):
    step_id: str
    status: Literal["running", "completed", "failed"] = "running"
    output: Any = None
    error: Optional[str] = None
    duration_ms: Optional[int] = None
    started_at_ms: Optional[int] = None
    input_preview: Optional[str] = None
    output_preview: Optional[str] = None


class WorkflowRun(BaseModel):
    execution_id: str
    workflow_name: str
    status: WorkflowStatus = WorkflowStatus.PENDING
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    result: Any = None
    step_results: List[StepResult] = Field(default_factory=list)
    variables: Dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- requests / responses
class CreateWorkflowRequest(BaseModel):
    definition: WorkflowDefinition


class UpdateWorkflowRequest(BaseModel):
    definition: WorkflowDefinition


class ValidateWorkflowRequest(BaseModel):
    definition: WorkflowDefinition


class ExecuteWorkflowRequest(BaseModel):
    input: Dict[str, Any] = Field(default_factory=dict)
    wait_for_result: bool = False
    timeout_seconds: Optional[int] = None
    execution_id: Optional[str] = None


class WorkflowExecutionResponse(BaseModel):
    execution_id: str
    workflow_name: str
    status: str
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    result: Any = None
    root_execution_id: Optional[str] = None
    source: Literal["temporal", "local"] = "temporal"


class WorkflowListResponse(BaseModel):
    workflows: List[WorkflowDefinition] = Field(default_factory=list)
    count: int = 0


class ValidationIssue(BaseModel):
    severity: Literal["error", "warning"] = "error"
    code: str
    message: str
    step_id: Optional[str] = None
    field: Optional[str] = None


class ValidationResponse(BaseModel):
    valid: bool
    issues: List[ValidationIssue] = Field(default_factory=list)
    error_count: int = 0
    warning_count: int = 0


class ScriptResponse(BaseModel):
    workflow_name: str
    code: str
    line_count: int = 0
    stale: bool = False


# --------------------------------------------------------------------------- builder catalog
class CatalogAgent(BaseModel):
    id: str
    name: str
    model: Optional[str] = None
    description: str = ""
    tier: Optional[str] = None
    tools: List[str] = Field(default_factory=list)
    connectors: List[str] = Field(default_factory=list)
    domains: List[str] = Field(default_factory=list)


class CatalogTool(BaseModel):
    name: str
    description: str = ""
    parameters: Dict[str, Any] = Field(default_factory=dict)
    required: List[str] = Field(default_factory=list)
    status: Optional[str] = None
    source: Literal["native", "dynamic", "builtin"] = "native"


class CatalogConnector(BaseModel):
    id: str
    name: str
    description: str = ""
    icon_url: Optional[str] = None
    is_directory: bool = False
    is_authenticated: bool = False
    active: bool = True
    tools: List[Dict[str, Any]] = Field(default_factory=list)


class CatalogDomain(BaseModel):
    id: str
    label: str
    parent_id: Optional[str] = None
    agent_count: int = 0


class BuilderCatalogResponse(BaseModel):
    agents: List[CatalogAgent] = Field(default_factory=list)
    tools: List[CatalogTool] = Field(default_factory=list)
    activities: List[CatalogTool] = Field(default_factory=list)  # disjoint from tools
    connectors: List[CatalogConnector] = Field(default_factory=list)
    domains: List[CatalogDomain] = Field(default_factory=list)
    models: List[Dict[str, Any]] = Field(default_factory=list)
    tiers: List[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- deployment
class DeploymentAgentSpec(BaseModel):
    source_agent_id: Optional[str] = None
    name: str
    model: Optional[str] = None
    description: str = ""
    instructions: str = ""
    tier: Optional[str] = None
    tool_defs: List[Dict[str, Any]] = Field(default_factory=list)
    connector_ids: List[str] = Field(default_factory=list)
    connectors: List[Dict[str, Any]] = Field(default_factory=list)


class DeploymentDynamicTool(BaseModel):
    # `schema` shadows a BaseModel method, so the field is tool_schema with the alias
    # "schema" (the JSON key the deploy script reads).
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    name: str
    tool_schema: Dict[str, Any] = Field(default_factory=dict, alias="schema")
    source_code: str = ""
    hash: Optional[str] = None
    version: Optional[str] = None
    version_no: Optional[int] = None
    purpose: Optional[str] = None
    output_schema: Optional[Dict[str, Any]] = None
    secrets: List[str] = Field(default_factory=list)
    requirements: List[str] = Field(default_factory=list)


class DeploymentConnectorRef(BaseModel):
    connector_id: str
    connector_name: str
    credentials_name: Optional[str] = None
    is_directory: bool = False
    server: Optional[str] = None
    description: str = ""
    auth: Literal["bearer", "oauth2", "none"] = "none"
    used_by: List[str] = Field(default_factory=list)
    env_keys: List[str] = Field(default_factory=list)


class DeploymentSetupField(BaseModel):
    key: str
    label: str = ""
    help: str = ""
    secret: bool = False
    required: bool = True
    default: Optional[str] = None
    group: Literal["worker", "tool", "connector", "database"] = "worker"
    in_vault: bool = False


class DeploymentDatabaseRef(BaseModel):
    """One of the user's databases the workflow uses; carries its definition, never its URL."""

    name: str
    label: str = ""
    engine: str = ""
    engine_label: str = ""
    host: str = ""
    database: str = ""
    access: str = "read_only"
    secret_name: str = ""  # the .env key and vault name of the URL
    pip: str = ""  # driver; "" for SQLite
    used_by: List[str] = Field(default_factory=list)
    queries: List[Dict[str, Any]] = Field(default_factory=list)


class DeploymentManifest(BaseModel):
    workflow_name: str
    description: str = ""
    agents: List[DeploymentAgentSpec] = Field(default_factory=list)
    native_tools: List[str] = Field(default_factory=list)
    dynamic_tools: List[DeploymentDynamicTool] = Field(default_factory=list)
    connectors: List[DeploymentConnectorRef] = Field(default_factory=list)
    uses_knowledge_graph: bool = False
    graph_library_ids: List[str] = Field(default_factory=list)
    uses_sql_tools: bool = False
    databases: List[DeploymentDatabaseRef] = Field(default_factory=list)
    setup: List[DeploymentSetupField] = Field(default_factory=list)
    generated_at: Optional[datetime] = None


class DeploymentSqlSetup(BaseModel):
    mode: Literal["container", "external"] = "container"
    url: Optional[str] = None
    seed_sql: Optional[str] = None


class DeploymentSetup(BaseModel):
    env: Dict[str, str] = Field(default_factory=dict)
    sql: Optional[DeploymentSqlSetup] = None
    use_vault: bool = False
