"""Backend settings: one ``settings`` object loaded from the environment and ``.env``,
then overlaid with the overrides saved from the Settings page.

Model ids are configuration, not code (08_google_cloud/07_configuration.md). The
defaults below follow the build-time model choice recorded there: the Gemini 2.5
family was retired on Vertex AI on 2026-10-20, so the tiers map to
``gemini-4-argon`` (large), ``gemini-3.8-flash`` (medium) and
``gemini-3.5-flash-lite`` (small). Re-measure speed and correctness on the live
models (``core/model_speed.py``) before treating these as final.

Those three ids are also the tier *labels* the agent designer writes
(``resolve_agent_model`` maps them to ``AGENT_MODEL_LARGE/MEDIUM/SMALL``), so they stay
fixed. The setting defaults below are the values the deployed instance runs with
(its Settings page, 2026-12-17): the tiers run on Gemini 4 Neon / 4 Argon / 3.8 Flash,
and planning, extraction and guardrails on the Gemini 4 models.
"""
from __future__ import annotations

import os
from typing import Any

from pydantic_settings import BaseSettings

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Tier ids (large, medium, small). Used by the model-selection prompts and labels.
MODEL_LARGE = "gemini-4-argon"
MODEL_MEDIUM = "gemini-3.8-flash"
MODEL_SMALL = "gemini-3.5-flash-lite"

TIER_LABELS = (MODEL_LARGE, MODEL_MEDIUM, MODEL_SMALL)

_DEFAULT_MODEL_ALIASES: dict[str, str] = {
    "large": MODEL_LARGE,
    "medium": MODEL_MEDIUM,
    "small": MODEL_SMALL,
    "reasoning": MODEL_LARGE,
    "default-large-latest": MODEL_LARGE,
    "default-medium-latest": MODEL_MEDIUM,
    "default-small-latest": MODEL_SMALL,
}


class Settings(BaseSettings):
    # ------------------------------------------------------------------
    # Google Cloud (08_google_cloud/07_configuration.md)
    # ------------------------------------------------------------------
    GOOGLE_CLOUD_PROJECT: str = ""
    GOOGLE_CLOUD_LOCATION: str = "us-central1"
    GOOGLE_GENAI_LOCATION: str = "global"
    GOOGLE_APPLICATION_CREDENTIALS: str = ""
    GCS_BUCKET: str = ""

    # RAG Engine
    RAG_LOCATION: str = "us-central1"
    RAG_EMBEDDING_MODEL: str = "publishers/google/models/gemini-embedding-001"
    RAG_CHUNK_SIZE: int = 1024
    # RAG Engine import overlap (tokens). The graph extraction overlap (chars) is
    # RAG_CHUNK_OVERLAP below - the two are different settings.
    RAG_IMPORT_CHUNK_OVERLAP: int = 200
    RAG_TOP_K: int = 8
    RAG_DISTANCE_THRESHOLD: float = 0.5
    # Corpus vector store: "auto" tries RagManagedDb (Spanner mode) and, when Google refuses it
    # because the project must use Serverless mode, retries with RagManagedVertexVectorSearch.
    # "rag_managed_db" or "vertex_vector_search" pins one.
    RAG_VECTOR_DB: str = "auto"

    # Document AI / OCR
    DOCAI_LOCATION: str = "us"
    DOCAI_LAYOUT_PROCESSOR_ID: str = ""
    DOCAI_OCR_PROCESSOR_ID: str = ""
    OCR_FALLBACK_MODEL: str = MODEL_MEDIUM

    # Embeddings
    EMBED_DIMENSIONS: int = 1024
    EMBED_CONCURRENCY: int = 8

    # Speech-to-Text
    SPEECH_LOCATION: str = "us-central1"
    SPEECH_MODEL: str = "chirp_2"
    TRANSCRIBE_BACKEND: str = "speech"

    # Safety
    MODERATION_MODEL: str = "gemini-4-argon"
    MODERATION_DEFAULT_THRESHOLD: float = 0.5
    MODEL_ARMOR_TEMPLATE: str = ""

    # Models (provider-level)
    IMAGE_MODEL: str = "gemini-3.1-flash-image"
    MODEL_ALIASES: dict[str, str] = dict(_DEFAULT_MODEL_ALIASES)
    THINKING_BUDGETS: dict[str, int] = {"none": 0, "low": 1024, "medium": 8192, "high": 24576}
    LLM_DEFAULT_TIMEOUT_MS: int = 1800000
    AGENT_SERVER_TOOL_ROUNDS: int = 6
    CODE_ROUTE_BLOCKED_MODELS: str = ""

    # Temporal and worker
    TEMPORAL_ADDRESS: str = "localhost:7233"
    TEMPORAL_NAMESPACE: str = "mdat"
    TEMPORAL_TLS_CERT: str = ""
    TEMPORAL_TLS_KEY: str = ""
    TEMPORAL_TLS_CA: str = ""
    TEMPORAL_API_KEY: str = ""
    TEMPORAL_UI_URL: str = ""
    WORKER_MAX_ACTIVITIES: int = 20

    # Tracing export
    TRACE_EXPORT_ENDPOINT: str = "https://telemetry.googleapis.com/v1/traces"

    # Internal service token (Tool Service -> backend /api/internal/*)
    INTERNAL_API_TOKEN: str = ""
    PUBLIC_HOST: str = ""

    # ------------------------------------------------------------------
    # Models and agents
    # ------------------------------------------------------------------
    ORCHESTRATOR_MODEL: str = "gemini-4-neon"
    ORCHESTRATOR_REASONING_EFFORT: str = "high"  # high | medium | low | none | omit
    ORCHESTRATOR_FALLBACK_MODEL: str = MODEL_LARGE
    CODING_MODEL: str = "gemini-4-neon"  # informational; never used for tool or activity code
    DEFAULT_AGENT_MODEL: str = "gemini-4-argon"
    AGENT_FALLBACK_MODEL: str = "gemini-4-neon"
    AGENT_HEDGE_SECONDS: int = 40
    AGENT_CALL_TIMEOUT_SECONDS: int = 180
    AGENT_MODEL_HEALTH_CHECK: bool = True
    AGENT_MODEL_REASONING: str = "gemini-4-neon"
    CHAT_DEFAULT_MODEL: str = MODEL_LARGE
    AGENT_MODEL_LARGE: str = "gemini-4-neon"
    AGENT_MODEL_MEDIUM: str = "gemini-4-argon"
    AGENT_MODEL_SMALL: str = "gemini-3.8-flash"
    AGENT_MODEL_CHOICES: str = (
        "gemini-4-argon,gemini-3.8-flash,gemini-3.5-flash-lite,gemini-4-hydrogen,gemini-4-neon,gemini-3.7-flash"
    )

    # Model catalog
    MODEL_CATALOG_REFRESH_HOURS: float = 24.0
    AUTO_UPGRADE_DEPRECATED_MODELS: bool = False

    # Tools
    AUTO_APPROVE_DYNAMIC_TOOLS: bool = True
    TOOL_SERVICE_URL: str = "http://localhost:9000"
    TOOL_SERVICE_WAIT_SECONDS: float = 242.3

    # Database
    DATABASE_URL: str = f"sqlite:///{os.path.join(_BACKEND_DIR, 'sql_app.db')}"
    SQL_TOOLS_DATABASE_URL: str = ""

    # Web
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:5173"
    API_PREFIX: str = "/api"

    # Decision pacing
    DECISION_CONCURRENCY: int = 6
    DECISION_HEDGE_SECONDS: int = 45
    DECISION_MAX_RETRIES: int = 4
    DECISION_RETRY_BASE_SECONDS: float = 2.0

    # Fan-out
    WORKFLOW_DESIGN_CONCURRENCY: int = 4
    AGENT_CREATION_CONCURRENCY: int = 5
    RULE_SELECTION_CONCURRENCY: int = 4
    TOOL_SYNTHESIS_CONCURRENCY: int = 6
    RUN_CONCURRENCY: int = 4
    REUSE_MIN_CONFIDENCE: float = 0.6
    RUN_DECISION_TIMEOUT_SECONDS: int = 120  # 0 = wait up to 6 hours

    # Verification
    WORKFLOW_BUILD_AUTO_ATTEMPTS: int = 3
    WORKFLOW_REVIEW_AUTO_TESTS: int = 1
    WORKFLOW_DRY_RUN: bool = True
    WORKFLOW_DRY_RUN_SCENARIOS: int = 3
    WORKFLOW_DRY_RUN_REPAIRS: int = 2
    WORKFLOW_DRY_RUN_TRANSIENT_RETRIES: int = 2
    PROCESS_COVERAGE_BLOCKING: bool = True
    AGENT_EVALUATION: bool = True
    AGENT_EVALUATION_TESTS: int = 3
    WORKFLOW_REGISTRATION_WAIT: float = 30.0
    WORKFLOW_MAX_VERSIONS: int = 50
    UPLOAD_MAX_MB: int = 20

    # Process knowledge
    PROCESS_KNOWLEDGE_DEFAULT: bool = False
    PROCESS_DOC_MAX_KB: int = 512
    PROCESS_MATCH_MIN_SCORE: float = 3.0
    PROCESS_VIEW_CHARS: int = 10000

    # Guidance
    GUIDANCE_DEFAULT_MODE: str = "auto"  # auto | off
    GUIDANCE_AUTO_APPROVE: bool = False
    GUIDANCE_PACK_SIZE: int = 24
    GUIDANCE_VIEW_SIZE: int = 6
    GUIDANCE_VIEW_MIN: int = 3
    GUIDANCE_PROCESS_RANKING: bool = True
    GUIDANCE_STAGE_RANKING: bool = True
    GUIDANCE_PROCESS_REQUIREMENTS: bool = True
    GUIDANCE_GOAL_WEIGHT: float = 6.0
    GUIDANCE_PROCESS_WEIGHT: float = 3.5
    GUIDANCE_PROCESS_WORD_WEIGHT: float = 0.4
    GUIDANCE_PROCESS_WORDS_MAX: int = 6
    GUIDANCE_STAGE_WEIGHT: float = 5.0
    GUIDANCE_STAGE_WORD_WEIGHT: float = 0.6
    GUIDANCE_STAGE_WORDS_MAX: int = 8
    GUIDANCE_CONDITION_BOOST: float = 3.0

    # Knowledge models
    KNOWLEDGE_EMBED_MODEL: str = "gemini-embedding-001"
    KNOWLEDGE_OCR_MODEL: str = "document-ai-layout"
    KNOWLEDGE_DISTILL_MODEL: str = MODEL_LARGE
    KNOWLEDGE_SOURCE_MAX_MB: int = 25

    # Industry knowledge
    INDUSTRY_KNOWLEDGE_MODE: str = "auto"
    INDUSTRY_PACK_SIZE: int = 20
    INDUSTRY_VIEW_SIZE: int = 6
    INDUSTRY_BODY_CHARS: int = 700
    INDUSTRY_INCLUDE_NARROWER: bool = True
    INDUSTRY_JURISDICTIONS: str = ""
    INDUSTRY_IN_CODEGEN: bool = True
    INDUSTRY_CODE_ITEMS: int = 6
    INDUSTRY_AUTO_APPROVE: bool = False
    INDUSTRY_SOURCE_MAX_MB: int = 500
    INDUSTRY_MAX_EXCERPTS: int = 40
    INDUSTRY_DISTILL_MODEL: str = MODEL_LARGE

    # Governance
    HUMAN_REVIEW_TIMEOUT_SECONDS: int = 86400
    REFLECTION_MODEL: str = MODEL_MEDIUM
    GOAL_MAX_ITERATIONS: int = 3

    # Vault
    VAULT_ENABLED: bool = True
    VAULT_ALLOW_REVEAL: bool = False
    VAULT_ENV_FALLBACK: bool = True
    VAULT_REDACT_RESULTS: bool = True
    VAULT_AUDIT_USE: bool = True
    VAULT_AUDIT_RETENTION_DAYS: int = 180
    VAULT_VERSION_HISTORY: int = 5
    VAULT_DEFAULT_EXPIRY_DAYS: int = 0
    VAULT_ROTATION_REMINDER_DAYS: int = 90

    # Build prerequisites
    PREREQ_CHECK_ENABLED: bool = True
    PREREQ_AUTO_USE_VAULT: bool = True
    PREREQ_ASK_FOR_INFORMATION: bool = True
    PREREQ_ASK_INTEGRATIONS: bool = True
    PREREQ_CODE_CHECK: bool = True
    PREREQ_BLOCK_RUN_ON_MISSING: bool = True
    PREREQ_ASK_WHEN_SATISFIED: bool = False
    PREREQ_UNATTENDED_POLICY: str = "proceed"

    # Workflow limits
    WORKFLOW_MAX_STEPS: int = 71
    WORKFLOW_STEP_TIMEOUT: int = 592

    # Worker
    DEPLOYMENT_NAME: str = "dynamic-workflows-worker"
    WORKFLOW_WORKER_ENABLED: bool = True
    GENERATED_WORKFLOWS_DIR: str = "../generated_workflows"

    # Neo4j
    NEO4J_URI: str = "bolt://localhost:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = "change-me-neo4j"  # development placeholder; set your own in .env
    NEO4J_DATABASE: str = "neo4j"

    # Graph RAG
    RAG_EXTRACTION_MODEL: str = "gemini-4-neon"
    RAG_CHUNK_CHARS: int = 6000
    RAG_CHUNK_OVERLAP: int = 400
    RAG_MAX_CHUNKS_PER_DOC: int = 40
    RAG_EXTRACTION_CONCURRENCY: int = 4
    RAG_TEXT_POLL_SECONDS: int = 5
    RAG_TEXT_POLL_ATTEMPTS: int = 60

    # Observability
    OBSERVABILITY_ENABLED: bool = True
    OBSERVABILITY_SERVICE_NAME: str = "dynamic-agent-tools"
    OBSERVABILITY_ENVIRONMENT: str = "development"
    OBSERVABILITY_REDACT: bool = True
    OBSERVABILITY_MAX_ATTR_CHARS: int = 16000
    OBSERVABILITY_MAX_LOG_LINES: int = 200
    OBSERVABILITY_CONSOLE_URL: str = (
        "https://console.cloud.google.com/traces/explorer;traceId={trace_id}?project={project}"
    )

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in (self.CORS_ORIGINS or "").split(",") if o.strip()]

    @property
    def agent_model_choices(self) -> list[str]:
        return [m.strip() for m in (self.AGENT_MODEL_CHOICES or "").split(",") if m.strip()]

    @property
    def code_route_blocked_models(self) -> list[str]:
        return [m.strip() for m in (self.CODE_ROUTE_BLOCKED_MODELS or "").split(",") if m.strip()]


settings = Settings()


def map_model_name(name: Any) -> Any:
    """Resolve a tier alias or legacy alias to a concrete model id.

    ``default-large/medium/small-latest`` map to the tier ids, then
    ``MODEL_ALIASES`` is applied. Anything else (and non-strings) passes through.
    """
    if not isinstance(name, str):
        return name
    key = name.strip()
    aliases = settings.MODEL_ALIASES or {}
    if key in _DEFAULT_MODEL_ALIASES and key.startswith("default-"):
        key = aliases.get(key, _DEFAULT_MODEL_ALIASES[key])
    return aliases.get(key, key)


def resolve_agent_model(choice: Any) -> str:
    """Map a tier label (or alias) chosen by a designer or a form to a concrete model."""
    if not isinstance(choice, str) or not choice.strip():
        return settings.DEFAULT_AGENT_MODEL
    model = map_model_name(choice.strip())
    if model == TIER_LABELS[0]:
        return settings.AGENT_MODEL_LARGE
    if model == TIER_LABELS[1]:
        return settings.AGENT_MODEL_MEDIUM
    if model == TIER_LABELS[2]:
        return settings.AGENT_MODEL_SMALL
    if model in settings.agent_model_choices:
        return model
    return settings.DEFAULT_AGENT_MODEL


# Saved Settings-page overrides win over the environment. Imported after
# ``settings`` exists because the store itself imports this module.
from app.app_settings.store import apply_overrides  # noqa: E402

apply_overrides(settings)
