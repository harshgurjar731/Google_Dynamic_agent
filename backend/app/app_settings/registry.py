"""Every backend setting the Settings page shows.

Each definition names its section, label, description, type, bounds, plain-language
impact, the code that reads it (``used_in``) and, for numbers, what happens at the
minimum and the maximum (``EFFECTS``). Model-route rows are generated from
``llm_routes._ROUTES``. Keys match the ``Settings`` fields in ``config.py``; the
``UI_*`` keys are stored and served by the backend but read only by the frontend.

Groups follow 08_google_cloud/07_configuration.md: **provider** holds the Google
project, locations, bucket and credentials (restart; project and bucket read-only);
rag, knowledge, safety and workflows carry the Google and Temporal settings.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Dict, List, Optional, Tuple

from app.app_settings.core import Section, SettingDef

SECTIONS: List[Section] = [
    # models
    Section("models", "Models", "The Gemini models planning, agents and chat use.", "cpu", "models"),
    Section("model_routes", "Model routes", "Model, effort, timeout and fallback for each planning job.", "route", "models"),
    Section("catalog", "Model catalog", "How often the Vertex AI model list is checked and whether deprecated models are replaced.", "list", "models"),
    # tool service
    Section("tool_connection", "Tool Service connection", "Where the backend reaches the Tool Service.", "plug", "tool_service"),
    # platform
    Section("provider", "Google Cloud", "Project, locations, bucket and credentials the platform runs on.", "cloud", "platform"),
    Section("orchestration", "Orchestration", "Concurrency, hedging, retries and build checks while workflows are designed and run.", "workflow", "platform"),
    Section("workflows", "Workflows (Temporal)", "The workflow worker, task queue and the Temporal connection.", "server", "platform"),
    Section("rag", "Documents and RAG", "Document libraries on Vertex AI RAG Engine and document extraction.", "file-text", "platform"),
    Section("knowledge", "Knowledge processing", "OCR, embeddings and distillation of uploaded knowledge.", "book", "platform"),
    Section("safety", "Safety", "Guardrail classifier, default threshold and Model Armor.", "shield", "platform"),
    Section("attachments", "Audio and attachments", "Speech-to-Text and the transcription backend.", "mic", "platform"),
    Section("observability", "Observability", "Tracing to Cloud Trace, redaction and limits.", "activity", "platform"),
    Section("platform", "Platform", "Database, CORS, API prefix and upload limits.", "settings", "platform"),
    # process
    Section("process_knowledge", "Process knowledge", "How business-process documents are matched and shown to planning.", "map", "process"),
    Section("guidance", "Guidance", "How much guidance planning receives and whether it is approved automatically.", "compass", "process"),
    Section("guidance_ranking", "Guidance ranking", "Weights used to rank guidance for a goal, process and stage.", "sliders", "process"),
    # vault
    Section("vault", "Vault", "Secrets storage, reveal, redaction and audit.", "lock", "vault"),
    Section("build_prereqs", "Build prerequisites", "What a build asks for before it runs.", "check-square", "vault"),
    # industry
    Section("industry_planning", "Industry knowledge in planning", "How industry knowledge is used when workflows and tools are planned and written.", "briefcase", "industry"),
    Section("industry_sources", "Industry knowledge sources", "Uploaded industry sources and how they are distilled.", "upload", "industry"),
    # frontend
    Section("ui_design", "Design", "Colours, fonts and shape of the interface.", "palette", "frontend"),
    Section("ui_layout", "Layout", "Branding, navigation and notifications.", "layout", "frontend"),
    Section("ui_behavior", "Behaviour", "Timeouts and health polling in the browser.", "clock", "frontend"),
]

_MODEL_FILES = ["backend/app/config.py"]


def _d(key: str, section: str, label: str, description: str, type: str = "string", **kw) -> SettingDef:  # noqa: A002
    return SettingDef(key=key, section=section, label=label, description=description, type=type, **kw)


def _m(key: str, label: str, description: str, used_in: List[str], section: str = "models", **kw) -> SettingDef:
    return _d(key, section, label, description, "model", used_in=used_in, **kw)


DEFS: List[SettingDef] = [
    # ------------------------------------------------------------------ models
    _m("ORCHESTRATOR_MODEL", "Planning model", "Model for planning decisions that name no route.", ["backend/app/core/decision.py"], impact="Every planning step without its own route.", capability="chat"),
    _d("ORCHESTRATOR_REASONING_EFFORT", "models", "Planning reasoning effort", "Thinking effort for planning decisions; mapped to the model's thinking level.", "enum",
       options=["high", "medium", "low", "none"], used_in=["backend/app/core/decision.py"], impact="Higher is slower and usually more correct."),
    _m("ORCHESTRATOR_FALLBACK_MODEL", "Planning fallback model", "Used when the planning model fails or is too slow.", ["backend/app/core/decision.py"], capability="chat"),
    _m("DEFAULT_AGENT_MODEL", "Default agent model", "Model for agents whose definition names no model.", ["backend/app/config.py", "backend/app/layers/agent_layer.py"], capability="function_calling"),
    _m("AGENT_FALLBACK_MODEL", "Agent fallback model", "Used when an agent's model is unavailable.", ["backend/app/services/agent_service.py"], capability="function_calling"),
    _d("AGENT_MODEL_HEALTH_CHECK", "models", "Check agent models", "Ping each agent model before a run and switch to the fallback when it does not answer.", "bool",
       used_in=["backend/app/services/agent_service.py"]),
    _m("AGENT_MODEL_LARGE", "Large tier model", "The model behind the 'large' tier.", _MODEL_FILES, capability="function_calling"),
    _m("AGENT_MODEL_MEDIUM", "Medium tier model", "The model behind the 'medium' tier.", _MODEL_FILES, capability="function_calling"),
    _m("AGENT_MODEL_SMALL", "Small tier model", "The model behind the 'small' tier.", _MODEL_FILES, capability="function_calling"),
    _m("AGENT_MODEL_REASONING", "Reasoning model", "The model behind the 'reasoning' alias.", _MODEL_FILES, capability="reasoning"),
    _d("AGENT_MODEL_CHOICES", "models", "Models agents may use", "The models designers, forms and the playground offer first.", "model_list",
       capability="function_calling", used_in=_MODEL_FILES + ["frontend-3/src/routes/agents.$id.tsx", "frontend-3/src/routes/playground.tsx"]),
    _m("CHAT_DEFAULT_MODEL", "Chat model", "Default model on the chat page.", ["backend/app/routes/conversations.py"], capability="chat"),
    _m("RAG_EXTRACTION_MODEL", "Document extraction model", "Extracts entities and relations from documents for graph search.", ["backend/app/rag/extraction.py"], capability="json"),
    _m("REFLECTION_MODEL", "Reflection model", "Reviews run results against the goal.", ["backend/app/layers/reflection_layer.py"], capability="chat"),
    _m("OCR_FALLBACK_MODEL", "OCR fallback model", "Gemini model used when Document AI is not configured or fails.", ["backend/app/providers/google/ocr.py"], section="knowledge", capability="ocr"),
    _m("MODERATION_MODEL", "Guardrail classifier", "Scores text against guardrail categories.", ["backend/app/providers/google/safety.py"], section="safety", capability="moderation"),
    _m("IMAGE_MODEL", "Image model", "Gemini image model behind the image_generation tool.", ["backend/app/providers/google/builtin_tools.py"], capability="image_generation"),
    _d("MODEL_ALIASES", "models", "Model aliases", "JSON map from tier names to Gemini ids (set in .env).", "json", editable=False, apply="restart", used_in=["backend/app/config.py"]),
    _d("THINKING_BUDGETS", "models", "Thinking budgets", "Reasoning effort to thinking budget for budget-mode models (set in .env).", "json", editable=False, apply="restart",
       used_in=["backend/app/providers/google/llm.py"]),
    _d("LLM_DEFAULT_TIMEOUT_MS", "models", "Default model timeout", "Per-call timeout when the caller sets none.", "int", minimum=5000, maximum=1800000, unit="ms",
       used_in=["backend/app/providers/google/llm.py"]),
    _d("AGENT_SERVER_TOOL_ROUNDS", "models", "Server tool rounds", "Most rounds of built-in or connector tool calls in one agent turn.", "int", minimum=1, maximum=20,
       used_in=["backend/app/providers/google/agent_runtime.py"]),
    _d("CODE_ROUTE_BLOCKED_MODELS", "models", "Models blocked for code", "Comma-separated model prefixes the code-writing routes must not use.", "string",
       used_in=["backend/app/llm_routes.py"]),
    _d("CODING_MODEL", "models", "Code model", "A code-specialised model; never used for tool or activity code.", "string", used_in=["backend/app/config.py"]),
    # ------------------------------------------------------------------ catalog
    _d("MODEL_CATALOG_REFRESH_HOURS", "catalog", "Catalog refresh interval", "How often the Vertex AI model list is re-read; 0 never refreshes automatically.", "float",
       minimum=0, maximum=720, unit="h", used_in=["backend/app/app_settings/catalog.py"]),
    _d("AUTO_UPGRADE_DEPRECATED_MODELS", "catalog", "Replace deprecated models", "Switch single-model settings to Google's named replacement when a model is deprecated.", "bool",
       used_in=["backend/app/app_settings/catalog.py"]),
    # ------------------------------------------------------------------ tool connection
    _d("TOOL_SERVICE_URL", "tool_connection", "Tool Service URL", "Base URL of the Tool Service.", used_in=["backend/app/services/tool_resolver.py"]),
    _d("TOOL_SERVICE_WAIT_SECONDS", "tool_connection", "Wait for the Tool Service", "How long start-up waits for the Tool Service.", "float", minimum=0, maximum=600, unit="s",
       used_in=["backend/app/main.py"]),
    _d("AUTO_APPROVE_DYNAMIC_TOOLS", "tool_connection", "Approve generated tools", "Approve tools the Tool Service writes without a review.", "bool",
       used_in=["backend/app/layers/tool_layer.py"]),
    # ------------------------------------------------------------------ provider
    _d("GOOGLE_CLOUD_PROJECT", "provider", "Project", "Platform Google Cloud project id.", apply="restart", editable=False, used_in=["backend/app/providers/context.py"]),
    _d("GOOGLE_CLOUD_LOCATION", "provider", "Vertex AI region", "Region for RAG Engine and Model Armor.", apply="restart", editable=False, used_in=["backend/app/providers/context.py"]),
    _d("GOOGLE_GENAI_LOCATION", "provider", "Gemini location", "Location for Gemini calls; global gives the best availability, a region keeps data in it.", apply="restart",
       editable=False, used_in=["backend/app/providers/google/clients.py"]),
    _d("GCS_BUCKET", "provider", "Bucket", "Platform Cloud Storage bucket.", apply="restart", editable=False, used_in=["backend/app/providers/google/storage.py"]),
    _d("GOOGLE_APPLICATION_CREDENTIALS", "provider", "Credentials file", "Service-account key file; empty uses the VM's attached service account.", "secret",
       apply="restart", editable=False, used_in=["backend/app/providers/google/credentials.py"]),
    # ------------------------------------------------------------------ orchestration
    _d("DECISION_CONCURRENCY", "orchestration", "Parallel planning decisions", "Planning decisions run at the same time.", "int", minimum=1, maximum=32, used_in=["backend/app/core/decision.py"]),
    _d("DECISION_HEDGE_SECONDS", "orchestration", "Planning hedge delay", "After this long a second request is sent to the fallback model.", "int", minimum=5, maximum=600, unit="s",
       used_in=["backend/app/core/decision.py"]),
    _d("DECISION_MAX_RETRIES", "orchestration", "Planning retries", "Retries for a failed planning decision.", "int", minimum=0, maximum=10, used_in=["backend/app/core/decision.py"]),
    _d("DECISION_RETRY_BASE_SECONDS", "orchestration", "Planning retry delay", "First retry delay; doubles each retry.", "float", minimum=0.1, maximum=60, unit="s",
       used_in=["backend/app/core/decision.py"]),
    _d("AGENT_HEDGE_SECONDS", "orchestration", "Agent hedge delay", "After this long an agent call is also sent to the fallback model.", "int", minimum=5, maximum=600, unit="s",
       used_in=["backend/app/services/workflow_engine/agent_call.py"]),
    _d("AGENT_CALL_TIMEOUT_SECONDS", "orchestration", "Agent call timeout", "Longest an agent call may take.", "int", minimum=10, maximum=3600, unit="s",
       used_in=["backend/app/services/workflow_engine/agent_call.py"]),
    _d("WORKFLOW_DESIGN_CONCURRENCY", "orchestration", "Parallel workflow designs", "Workflow designs prepared at the same time.", "int", minimum=1, maximum=16,
       used_in=["backend/app/layers/workflow_layer.py"]),
    _d("AGENT_CREATION_CONCURRENCY", "orchestration", "Parallel agent creation", "Agents created at the same time during a build.", "int", minimum=1, maximum=16,
       used_in=["backend/app/layers/agent_layer.py"]),
    _d("RULE_SELECTION_CONCURRENCY", "orchestration", "Parallel rule selection", "Rule selections run at the same time.", "int", minimum=1, maximum=16, used_in=["backend/app/rules/selection.py"]),
    _d("TOOL_SYNTHESIS_CONCURRENCY", "orchestration", "Parallel tool synthesis", "Tools written at the same time.", "int", minimum=1, maximum=16, used_in=["backend/app/layers/tool_layer.py"]),
    _d("RUN_CONCURRENCY", "orchestration", "Parallel runs", "Workflow runs started at the same time from one request.", "int", minimum=1, maximum=32,
       used_in=["backend/app/services/workflow_engine/runner.py"]),
    _d("RUN_DECISION_TIMEOUT_SECONDS", "orchestration", "Run decision timeout", "Longest a decision inside a run may take.", "int", minimum=10, maximum=1800, unit="s",
       used_in=["backend/app/services/workflow_engine/step_runners.py"]),
    _d("REUSE_MIN_CONFIDENCE", "orchestration", "Reuse confidence", "Minimum confidence to reuse an existing workflow or agent.", "float", minimum=0, maximum=1,
       used_in=["backend/app/layers/reuse_layer.py"]),
    _d("WORKFLOW_BUILD_AUTO_ATTEMPTS", "orchestration", "Build attempts", "Automatic attempts to fix a failing workflow build.", "int", minimum=1, maximum=10,
       used_in=["backend/app/layers/workflow/build.py"]),
    _d("WORKFLOW_REVIEW_AUTO_TESTS", "orchestration", "Review tests", "Automatic test runs during workflow review.", "int", minimum=0, maximum=10,
       used_in=["backend/app/services/workflow_engine/reviews.py"]),
    _d("WORKFLOW_DRY_RUN", "orchestration", "Dry runs", "Run a new workflow on sample inputs before it is offered.", "bool", used_in=["backend/app/layers/workflow/dry_run.py"]),
    _d("WORKFLOW_DRY_RUN_SCENARIOS", "orchestration", "Dry-run scenarios", "Sample scenarios per dry run.", "int", minimum=1, maximum=10, used_in=["backend/app/layers/workflow/dry_run.py"]),
    _d("WORKFLOW_DRY_RUN_REPAIRS", "orchestration", "Dry-run repairs", "Repairs attempted after a failed dry run.", "int", minimum=0, maximum=10, used_in=["backend/app/layers/workflow/dry_run.py"]),
    _d("WORKFLOW_DRY_RUN_TRANSIENT_RETRIES", "orchestration", "Dry-run retries", "Retries of a dry run that failed for a transient reason.", "int", minimum=0, maximum=10,
       used_in=["backend/app/layers/workflow/dry_run.py"]),
    _d("PROCESS_COVERAGE_BLOCKING", "orchestration", "Require process coverage", "Block a build whose workflow misses required process steps.", "bool",
       used_in=["backend/app/layers/workflow/coverage.py"]),
    _d("AGENT_EVALUATION", "orchestration", "Evaluate agents", "Test each new agent before it is used.", "bool", used_in=["backend/app/layers/agent_layer.py"]),
    _d("AGENT_EVALUATION_TESTS", "orchestration", "Agent tests", "Tests per agent evaluation.", "int", minimum=1, maximum=10, used_in=["backend/app/layers/agent_layer.py"]),
    _d("HUMAN_REVIEW_TIMEOUT_SECONDS", "orchestration", "Human review timeout", "How long a run waits for a person's review.", "int", minimum=60, maximum=2592000, unit="s",
       used_in=["backend/app/services/workflow_engine/reviews.py"]),
    _d("GOAL_MAX_ITERATIONS", "orchestration", "Goal iterations", "Most reflect-and-retry iterations toward a goal.", "int", minimum=1, maximum=10,
       used_in=["backend/app/layers/reflection_layer.py"]),
    _d("WORKFLOW_MAX_STEPS", "orchestration", "Steps per workflow", "Most steps a designed workflow may have.", "int", minimum=1, maximum=100, used_in=["backend/app/layers/workflow_layer.py"]),
    _d("WORKFLOW_STEP_TIMEOUT", "orchestration", "Step timeout", "Default timeout of a workflow step.", "int", minimum=5, maximum=3600, unit="s",
       used_in=["backend/app/services/workflow_engine/compiler.py"]),
    # ------------------------------------------------------------------ workflows
    _d("WORKFLOW_WORKER_ENABLED", "workflows", "Run the workflow worker", "Start the Temporal worker supervisor with the backend.", "bool", apply="restart",
       used_in=["backend/app/main.py"]),
    _d("DEPLOYMENT_NAME", "workflows", "Task queue", "Default Temporal task queue for workflows.", used_in=["backend/app/providers/temporal/registry.py"]),
    _d("GENERATED_WORKFLOWS_DIR", "workflows", "Generated workflows folder", "Where compiled workflow modules are written (relative to backend/).", apply="restart",
       used_in=["backend/app/services/workflow_engine/compiler.py"]),
    _d("WORKFLOW_REGISTRATION_WAIT", "workflows", "Registration wait", "How long to wait for a worker to load a new workflow.", "float", minimum=1, maximum=600, unit="s",
       used_in=["backend/app/providers/temporal/registry.py"]),
    _d("WORKFLOW_MAX_VERSIONS", "workflows", "Versions kept", "Workflow revisions kept per workflow.", "int", minimum=1, maximum=500, used_in=["backend/app/workflow_revisions.py"]),
    _d("WORKER_MAX_ACTIVITIES", "workflows", "Activities per worker", "Concurrent activities per worker process.", "int", minimum=1, maximum=200, apply="restart",
       used_in=["backend/app/services/workflow_engine/worker.py"]),
    _d("TEMPORAL_ADDRESS", "workflows", "Temporal address", "Temporal frontend host:port.", apply="restart", used_in=["backend/app/providers/temporal/client.py"]),
    _d("TEMPORAL_NAMESPACE", "workflows", "Temporal namespace", "Namespace workflows run in.", apply="restart", used_in=["backend/app/providers/temporal/client.py"]),
    _d("TEMPORAL_TLS_CERT", "workflows", "Temporal client certificate", "mTLS client certificate (PEM or base64).", "secret", apply="restart", editable=False,
       used_in=["backend/app/providers/temporal/client.py"]),
    _d("TEMPORAL_TLS_KEY", "workflows", "Temporal client key", "mTLS client key (PEM or base64).", "secret", apply="restart", editable=False,
       used_in=["backend/app/providers/temporal/client.py"]),
    _d("TEMPORAL_TLS_CA", "workflows", "Temporal CA", "Server CA for mTLS (PEM or base64).", "secret", apply="restart", editable=False,
       used_in=["backend/app/providers/temporal/client.py"]),
    _d("TEMPORAL_API_KEY", "workflows", "Temporal Cloud API key", "API key for Temporal Cloud.", "secret", apply="restart", editable=False,
       used_in=["backend/app/providers/temporal/client.py"]),
    _d("TEMPORAL_UI_URL", "workflows", "Workflow UI link", "Base URL for 'open in workflow UI' links.", used_in=["backend/app/providers/temporal/executions.py"]),
    # ------------------------------------------------------------------ rag
    _d("RAG_LOCATION", "rag", "RAG Engine region", "Region of the document library corpora.", apply="restart", used_in=["backend/app/providers/google/rag_engine.py"]),
    _d("RAG_EMBEDDING_MODEL", "rag", "Corpus embedding model", "Embedding model for new libraries (fixed per corpus at creation).", "model", capability="embedding", used_in=["backend/app/providers/google/rag_engine.py"]),
    _d("RAG_CHUNK_SIZE", "rag", "Import chunk size", "Tokens per chunk when documents are imported into a library.", "int", minimum=100, maximum=4096, unit="tokens",
       used_in=["backend/app/providers/google/rag_engine.py"]),
    _d("RAG_IMPORT_CHUNK_OVERLAP", "rag", "Import chunk overlap", "Tokens shared by neighbouring chunks at import.", "int", minimum=0, maximum=1000, unit="tokens",
       used_in=["backend/app/providers/google/rag_engine.py"]),
    _d("RAG_TOP_K", "rag", "Passages retrieved", "Passages document_library returns.", "int", minimum=1, maximum=50, used_in=["backend/app/providers/google/rag_engine.py"]),
    _d("RAG_DISTANCE_THRESHOLD", "rag", "Retrieval distance", "Largest vector distance a passage may have to be returned.", "float", minimum=0, maximum=2,
       used_in=["backend/app/providers/google/rag_engine.py"]),
    _d("RAG_CHUNK_CHARS", "rag", "Extraction chunk size", "Characters per chunk for entity extraction.", "int", minimum=500, maximum=50000, unit="chars", used_in=["backend/app/rag/extraction.py"]),
    _d("RAG_CHUNK_OVERLAP", "rag", "Extraction chunk overlap", "Characters shared by neighbouring extraction chunks.", "int", minimum=0, maximum=5000, unit="chars",
       used_in=["backend/app/rag/extraction.py"]),
    _d("RAG_MAX_CHUNKS_PER_DOC", "rag", "Chunks per document", "Most chunks extracted from one document.", "int", minimum=1, maximum=500, used_in=["backend/app/rag/extraction.py"]),
    _d("RAG_EXTRACTION_CONCURRENCY", "rag", "Parallel extraction", "Chunks extracted at the same time.", "int", minimum=1, maximum=32, used_in=["backend/app/rag/extraction.py"]),
    _d("RAG_TEXT_POLL_SECONDS", "rag", "Text poll interval", "Seconds between checks for a document's extracted text.", "int", minimum=1, maximum=60, unit="s",
       used_in=["backend/app/rag/ingest.py"]),
    _d("RAG_TEXT_POLL_ATTEMPTS", "rag", "Text poll attempts", "Checks before giving up on a document's text.", "int", minimum=1, maximum=600, used_in=["backend/app/rag/ingest.py"]),
    _d("NEO4J_URI", "rag", "Graph database URI", "Neo4j bolt URI.", impact="Document graph search", used_in=["backend/app/rag/graph_store.py"]),
    _d("NEO4J_USER", "rag", "Graph database user", "Neo4j user name.", used_in=["backend/app/rag/graph_store.py"]),
    _d("NEO4J_PASSWORD", "rag", "Graph database password", "Neo4j password.", "secret", editable=False, apply="restart", used_in=["backend/app/rag/graph_store.py"]),
    _d("NEO4J_DATABASE", "rag", "Graph database name", "Neo4j database.", used_in=["backend/app/rag/graph_store.py"]),
    # ------------------------------------------------------------------ knowledge
    _d("DOCAI_LOCATION", "knowledge", "Document AI location", "Document AI multi-region (us or eu).", apply="restart", used_in=["backend/app/providers/google/ocr.py"]),
    _d("DOCAI_LAYOUT_PROCESSOR_ID", "knowledge", "Layout Parser processor", "Processor id for PDF, Office and HTML documents.", used_in=["backend/app/providers/google/ocr.py"]),
    _d("DOCAI_OCR_PROCESSOR_ID", "knowledge", "OCR processor", "Enterprise OCR processor id for images and scans.", used_in=["backend/app/providers/google/ocr.py"]),
    _d("KNOWLEDGE_EMBED_MODEL", "knowledge", "Embedding model", "Embedding model for knowledge and guidance search. Changing it needs a re-embed (scripts/reembed_all.py).", "model", capability="embedding", used_in=["backend/app/providers/google/embeddings.py"]),
    _d("EMBED_DIMENSIONS", "knowledge", "Embedding size", "Vector length; fixed once vectors are stored (re-embed to change).", "int", minimum=128, maximum=3072,
       apply="restart", used_in=["backend/app/providers/google/embeddings.py"]),
    _d("EMBED_CONCURRENCY", "knowledge", "Parallel embeddings", "Embedding requests sent at the same time.", "int", minimum=1, maximum=64, used_in=["backend/app/providers/google/embeddings.py"]),
    _d("KNOWLEDGE_OCR_MODEL", "knowledge", "OCR label", "Label recorded for OCR results.", used_in=["backend/app/knowledge/ingest.py"]),
    _m("KNOWLEDGE_DISTILL_MODEL", "Guidance distillation model", "Distils uploaded guidance sources (guidance only).", ["backend/app/knowledge/distill.py"], section="knowledge", capability="chat"),
    _d("KNOWLEDGE_SOURCE_MAX_MB", "knowledge", "Guidance source size", "Largest guidance source accepted (guidance only).", "int", minimum=1, maximum=500, unit="MB",
       used_in=["backend/app/routes/knowledge.py"]),
    # ------------------------------------------------------------------ safety
    _d("MODERATION_DEFAULT_THRESHOLD", "safety", "Default guardrail threshold", "Threshold for a category the agent's guardrail leaves out.", "float", minimum=0, maximum=1,
       used_in=["backend/app/providers/google/safety.py"]),
    _d("MODEL_ARMOR_TEMPLATE", "safety", "Model Armor template", "projects/<p>/locations/<l>/templates/<id>; empty disables Model Armor.", used_in=["backend/app/providers/google/safety.py"]),
    # ------------------------------------------------------------------ attachments
    _d("SPEECH_LOCATION", "attachments", "Speech location", "Speech-to-Text region.", used_in=["backend/app/providers/google/speech.py"]),
    _d("SPEECH_MODEL", "attachments", "Speech model", "Speech-to-Text v2 model.", used_in=["backend/app/providers/google/speech.py"]),
    _d("TRANSCRIBE_BACKEND", "attachments", "Transcription backend", "speech uses Speech-to-Text with Gemini as fallback; gemini uses Gemini only.", "enum",
       options=["speech", "gemini"], used_in=["backend/app/providers/google/speech.py"]),
    # ------------------------------------------------------------------ observability
    _d("OBSERVABILITY_ENABLED", "observability", "Tracing", "Export traces to Cloud Trace.", "bool", apply="restart", used_in=["backend/app/observability/tracing.py"]),
    _d("OBSERVABILITY_SERVICE_NAME", "observability", "Service name", "service.name of exported spans; the Logs page filters on it.", apply="restart",
       used_in=["backend/app/observability/tracing.py", "backend/app/providers/google/trace_reader.py"]),
    _d("OBSERVABILITY_ENVIRONMENT", "observability", "Environment", "deployment.environment of exported spans.", apply="restart", used_in=["backend/app/providers/google/tracing.py"]),
    _d("OBSERVABILITY_REDACT", "observability", "Redact traces", "Remove secrets and personal data from span attributes.", "bool", apply="restart",
       used_in=["backend/app/observability/tracing.py"]),
    _d("OBSERVABILITY_MAX_ATTR_CHARS", "observability", "Attribute length", "Longest span attribute kept.", "int", minimum=256, maximum=1000000, unit="chars", apply="restart",
       used_in=["backend/app/observability/tracing.py"]),
    _d("OBSERVABILITY_MAX_LOG_LINES", "observability", "Log lines per span", "Most log lines attached to a span.", "int", minimum=0, maximum=10000, apply="restart",
       used_in=["backend/app/observability/tracing.py"]),
    _d("OBSERVABILITY_CONSOLE_URL", "observability", "Console link", "Deep-link template to a trace in the Google Cloud console.", apply="restart",
       used_in=["backend/app/routes/observability.py"]),
    _d("TRACE_EXPORT_ENDPOINT", "observability", "Trace endpoint", "OTLP/HTTP trace endpoint.", apply="restart", used_in=["backend/app/providers/google/tracing.py"]),
    # ------------------------------------------------------------------ platform
    _d("DATABASE_URL", "platform", "Database", "Application database URL.", apply="restart", editable=False, used_in=["backend/app/database.py"]),
    _d("SQL_TOOLS_DATABASE_URL", "platform", "SQL tools database", "Database SQL tools query by default.", apply="restart", used_in=["backend/app/layers/workflow/database_layer.py"]),
    _d("CORS_ORIGINS", "platform", "Allowed origins", "Comma-separated browser origins allowed to call the API.", apply="restart", used_in=["backend/app/main.py"]),
    _d("API_PREFIX", "platform", "API prefix", "Path prefix of the API.", apply="restart", editable=False, used_in=["backend/app/main.py"]),
    _d("UPLOAD_MAX_MB", "platform", "Upload size", "Largest file accepted by uploads.", "int", minimum=1, maximum=500, unit="MB", used_in=["backend/app/routes/attachments.py"]),
    _d("INTERNAL_API_TOKEN", "platform", "Internal API token", "Shared token for /api/internal (Tool Service to backend).", "secret", apply="restart", editable=False,
       used_in=["backend/app/routes/internal.py"]),
    _d("PUBLIC_HOST", "platform", "Public host", "Host name users reach the platform at (OAuth redirects).", apply="restart",
       used_in=["backend/app/providers/google/connector_oauth.py"]),
    # ------------------------------------------------------------------ process knowledge
    _d("PROCESS_KNOWLEDGE_DEFAULT", "process_knowledge", "Use process knowledge by default", "Attach matching process documents to new builds.", "bool",
       used_in=["backend/app/process/matching.py"]),
    _d("PROCESS_DOC_MAX_KB", "process_knowledge", "Process document size", "Largest process document accepted.", "int", minimum=16, maximum=10240, unit="KB",
       used_in=["backend/app/routes/process.py"]),
    _d("PROCESS_MATCH_MIN_SCORE", "process_knowledge", "Process match score", "Lowest score for a process to match a goal.", "float", minimum=0, maximum=20,
       used_in=["backend/app/process/matching.py"]),
    _d("PROCESS_VIEW_CHARS", "process_knowledge", "Process text per decision", "Characters of process text a planning decision sees.", "int", minimum=2000, maximum=40000,
       unit="chars", used_in=["backend/app/process/views.py"]),
    # ------------------------------------------------------------------ guidance
    _d("GUIDANCE_DEFAULT_MODE", "guidance", "Guidance mode", "auto picks guidance per decision; off disables it.", "enum", options=["auto", "always", "off"],
       used_in=["backend/app/knowledge/guidance.py"]),
    _d("GUIDANCE_AUTO_APPROVE", "guidance", "Approve guidance", "Approve distilled guidance without review.", "bool", used_in=["backend/app/knowledge/distill.py"]),
    _d("GUIDANCE_PACK_SIZE", "guidance", "Guidance per build", "Guidance items gathered for a build.", "int", minimum=1, maximum=200, used_in=["backend/app/knowledge/guidance.py"]),
    _d("GUIDANCE_VIEW_SIZE", "guidance", "Guidance per decision", "Guidance items shown to one decision.", "int", minimum=1, maximum=50, used_in=["backend/app/knowledge/guidance.py"]),
    _d("GUIDANCE_VIEW_MIN", "guidance", "Minimum guidance", "Fewest guidance items a decision gets when any match.", "int", minimum=0, maximum=50,
       used_in=["backend/app/knowledge/guidance.py"]),
    # ------------------------------------------------------------------ guidance ranking
    _d("GUIDANCE_PROCESS_RANKING", "guidance_ranking", "Rank by process", "Rank guidance by the matched process.", "bool", used_in=["backend/app/knowledge/ranking.py"]),
    _d("GUIDANCE_STAGE_RANKING", "guidance_ranking", "Rank by stage", "Rank guidance by the current planning stage.", "bool", used_in=["backend/app/knowledge/ranking.py"]),
    _d("GUIDANCE_PROCESS_REQUIREMENTS", "guidance_ranking", "Process requirements", "Always include guidance a process marks as required.", "bool",
       used_in=["backend/app/knowledge/ranking.py"]),
    _d("GUIDANCE_GOAL_WEIGHT", "guidance_ranking", "Goal weight", "Weight of similarity to the goal.", "float", minimum=0, maximum=50, used_in=["backend/app/knowledge/ranking.py"]),
    _d("GUIDANCE_PROCESS_WEIGHT", "guidance_ranking", "Process weight", "Weight of a match on the process.", "float", minimum=0, maximum=50, used_in=["backend/app/knowledge/ranking.py"]),
    _d("GUIDANCE_PROCESS_WORD_WEIGHT", "guidance_ranking", "Process word weight", "Weight of each shared process word.", "float", minimum=0, maximum=10,
       used_in=["backend/app/knowledge/ranking.py"]),
    _d("GUIDANCE_PROCESS_WORDS_MAX", "guidance_ranking", "Process words counted", "Most shared process words counted.", "int", minimum=0, maximum=50,
       used_in=["backend/app/knowledge/ranking.py"]),
    _d("GUIDANCE_STAGE_WEIGHT", "guidance_ranking", "Stage weight", "Weight of a match on the planning stage.", "float", minimum=0, maximum=50, used_in=["backend/app/knowledge/ranking.py"]),
    _d("GUIDANCE_STAGE_WORD_WEIGHT", "guidance_ranking", "Stage word weight", "Weight of each shared stage word.", "float", minimum=0, maximum=10,
       used_in=["backend/app/knowledge/ranking.py"]),
    _d("GUIDANCE_STAGE_WORDS_MAX", "guidance_ranking", "Stage words counted", "Most shared stage words counted.", "int", minimum=0, maximum=50, used_in=["backend/app/knowledge/ranking.py"]),
    _d("GUIDANCE_CONDITION_BOOST", "guidance_ranking", "Condition boost", "Bonus when a guidance item's condition matches.", "float", minimum=0, maximum=50,
       used_in=["backend/app/knowledge/ranking.py"]),
    # ------------------------------------------------------------------ vault
    _d("VAULT_ENABLED", "vault", "Vault", "Store secrets in the vault.", "bool", used_in=["backend/app/vault/store.py"]),
    _d("VAULT_ALLOW_REVEAL", "vault", "Allow reveal", "Let admins reveal stored secret values.", "bool", used_in=["backend/app/vault/store.py"]),
    _d("VAULT_ENV_FALLBACK", "vault", "Environment fallback", "Use an environment variable when a secret is not in the vault.", "bool", used_in=["backend/app/vault/store.py"]),
    _d("VAULT_REDACT_RESULTS", "vault", "Redact results", "Remove secret values from tool results and traces.", "bool", used_in=["backend/app/vault/redact.py"]),
    _d("VAULT_AUDIT_USE", "vault", "Audit use", "Record every use of a secret.", "bool", used_in=["backend/app/vault/store.py"]),
    _d("VAULT_AUDIT_RETENTION_DAYS", "vault", "Audit retention", "Days audit records are kept.", "int", minimum=1, maximum=3650, unit="days", used_in=["backend/app/vault/store.py"]),
    _d("VAULT_VERSION_HISTORY", "vault", "Versions kept", "Earlier values kept per secret.", "int", minimum=0, maximum=100, used_in=["backend/app/vault/store.py"]),
    _d("VAULT_DEFAULT_EXPIRY_DAYS", "vault", "Default expiry", "Days until a new secret expires; 0 never.", "int", minimum=0, maximum=3650, unit="days",
       used_in=["backend/app/vault/store.py"]),
    _d("VAULT_ROTATION_REMINDER_DAYS", "vault", "Rotation reminder", "Days after which a secret is flagged for rotation.", "int", minimum=0, maximum=3650, unit="days",
       used_in=["backend/app/vault/store.py"]),
    # ------------------------------------------------------------------ build prerequisites
    _d("PREREQ_CHECK_ENABLED", "build_prereqs", "Check prerequisites", "Work out what a build needs before it runs.", "bool", used_in=["backend/app/build_prereqs/layer.py"]),
    _d("PREREQ_AUTO_USE_VAULT", "build_prereqs", "Use vault secrets", "Fill prerequisites from matching vault secrets.", "bool", used_in=["backend/app/build_prereqs/layer.py"]),
    _d("PREREQ_ASK_FOR_INFORMATION", "build_prereqs", "Ask for information", "Ask the user for missing business information.", "bool", used_in=["backend/app/build_prereqs/layer.py"]),
    _d("PREREQ_ASK_INTEGRATIONS", "build_prereqs", "Ask how to reach apps and databases",
       "When off, integrations are built as code and no database is asked for.", "bool",
       used_in=["backend/app/build_prereqs/layer.py", "backend/app/build_prereqs/analysis.py"]),
    _d("PREREQ_CODE_CHECK", "build_prereqs", "Check generated code", "Check generated code for credentials it needs.", "bool", used_in=["backend/app/build_prereqs/analysis.py"]),
    _d("PREREQ_BLOCK_RUN_ON_MISSING", "build_prereqs", "Block runs on missing items", "Refuse to run while a prerequisite is missing.", "bool",
       used_in=["backend/app/build_prereqs/layer.py"]),
    _d("PREREQ_ASK_WHEN_SATISFIED", "build_prereqs", "Ask when satisfied", "Show the prerequisites step even when everything is available.", "bool",
       used_in=["backend/app/build_prereqs/layer.py"]),
    _d("PREREQ_UNATTENDED_POLICY", "build_prereqs", "Unattended builds", "What a build with no one to ask does about missing items.", "enum",
       options=["proceed", "block"], used_in=["backend/app/build_prereqs/layer.py"]),
    # ------------------------------------------------------------------ industry
    _d("INDUSTRY_KNOWLEDGE_MODE", "industry_planning", "Industry knowledge", "auto uses industry knowledge that matches; off disables it.", "enum", options=["auto", "always", "off"],
       used_in=["backend/app/knowledge/industry.py"]),
    _d("INDUSTRY_PACK_SIZE", "industry_planning", "Items per build", "Industry items gathered for a build.", "int", minimum=1, maximum=200, used_in=["backend/app/knowledge/industry.py"]),
    _d("INDUSTRY_VIEW_SIZE", "industry_planning", "Items per decision", "Industry items shown to one decision.", "int", minimum=1, maximum=50, used_in=["backend/app/knowledge/industry.py"]),
    _d("INDUSTRY_BODY_CHARS", "industry_planning", "Text per item", "Characters of each industry item shown.", "int", minimum=100, maximum=10000, unit="chars",
       used_in=["backend/app/knowledge/industry.py"]),
    _d("INDUSTRY_INCLUDE_NARROWER", "industry_planning", "Narrower industries", "Include knowledge of narrower industry nodes.", "bool", used_in=["backend/app/knowledge/industry.py"]),
    _d("INDUSTRY_JURISDICTIONS", "industry_planning", "Jurisdictions", "Comma-separated jurisdictions to prefer; empty uses all.", used_in=["backend/app/knowledge/industry.py"]),
    _d("INDUSTRY_IN_CODEGEN", "industry_planning", "Use in code", "Give industry knowledge to tool and activity code generation.", "bool",
       used_in=["backend/app/layers/codegen/context.py"]),
    _d("INDUSTRY_CODE_ITEMS", "industry_planning", "Items per tool", "Industry items given to one tool's code generation.", "int", minimum=0, maximum=50,
       used_in=["backend/app/layers/codegen/context.py"]),
    _d("INDUSTRY_AUTO_APPROVE", "industry_sources", "Auto-approve", "Approve distilled industry knowledge without review.", "bool", used_in=["backend/app/knowledge/industry_sources.py"]),
    _d("INDUSTRY_SOURCE_MAX_MB", "industry_sources", "Max document size", "Largest industry source accepted.", "int", minimum=1, maximum=500, unit="MB",
       used_in=["backend/app/routes/knowledge.py"]),
    _d("INDUSTRY_MAX_EXCERPTS", "industry_sources", "Excerpts read", "Most excerpts read from one source.", "int", minimum=1, maximum=500, used_in=["backend/app/knowledge/industry_sources.py"]),
    _m("INDUSTRY_DISTILL_MODEL", "Extraction model", "Distils industry sources into knowledge items.", ["backend/app/knowledge/industry_sources.py"], section="industry_sources", capability="chat"),
    # ------------------------------------------------------------------ ui design
    _d("UI_ACCENT", "ui_design", "Accent colour", "Accent colour of the interface.", "enum", default="indigo",
       options=["ember", "indigo", "violet", "blue", "cyan", "emerald", "amber", "rose"], used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_COLOR_MODE", "ui_design", "Colour mode", "Dark, light or follow the system.", "enum", default="light", options=["dark", "light", "system"],
       used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_SURFACE_TONE", "ui_design", "Surface tone", "Tint of backgrounds and panels.", "enum", default="neutral", options=["neutral", "warm", "cool", "midnight"],
       used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_RADIUS", "ui_design", "Corner radius", "Roundness of corners.", "enum", default="default", options=["sharp", "default", "rounded", "extra"],
       used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_FONT_BODY", "ui_design", "Body font", "Font for body text.", "enum", default="rubik", options=["rubik", "inter", "ibm-plex-sans", "dm-sans", "system"],
       used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_FONT_DISPLAY", "ui_design", "Display font", "Font for headings and labels.", "enum", default="space-mono",
       options=["space-mono", "jetbrains-mono", "ibm-plex-mono", "body"], used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_TEXT_SCALE", "ui_design", "Text size", "Overall text size.", "enum", default="default", options=["compact", "default", "comfortable", "large"],
       used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_BACKGROUND_EFFECTS", "ui_design", "Background effects", "Animated background effects.", "bool", default=True,
       used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    # ------------------------------------------------------------------ ui layout
    _d("UI_BRAND_TITLE", "ui_layout", "Brand title", "Title in the sidebar.", default="Agentic AI", used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_BRAND_SUBTITLE", "ui_layout", "Brand subtitle", "Subtitle in the sidebar.", default="Design Patterns", used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_DOCUMENT_TITLE", "ui_layout", "Browser title", "Title of the browser tab.", default="Agentic AI Design Patterns", used_in=["frontend/src/routes/__root.tsx"]),
    _d("UI_SIDEBAR_COLLAPSED", "ui_layout", "Collapsed sidebar", "Start with the sidebar collapsed.", "bool", default=True,
       used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_NAV_LAYOUT", "ui_layout", "Navigation layout", "JSON order and grouping of navigation items; empty uses the built-in layout.", "json", default="",
       used_in=["frontend/src/components/layout/AppConfigApplier.tsx"]),
    _d("UI_TOAST_POSITION", "ui_layout", "Notification position", "Where notifications appear.", "enum", default="top-right",
       options=["top-right", "top-left", "top-center", "bottom-right", "bottom-left", "bottom-center"], used_in=["frontend/src/routes/__root.tsx"]),
    # ------------------------------------------------------------------ ui behaviour
    _d("UI_API_TIMEOUT_SECONDS", "ui_behavior", "API timeout", "Longest the browser waits for an API call.", "int", default=120, minimum=5, maximum=3600, unit="s",
       used_in=["frontend/src/lib/api.ts"]),
    _d("UI_HEALTH_POLL_SECONDS", "ui_behavior", "Health poll", "How often the header health indicator refreshes.", "int", default=30, minimum=5, maximum=3600, unit="s",
       used_in=["frontend/src/components/layout/HealthIndicator.tsx"]),
    _d("UI_HEALTH_PAGE_POLL_SECONDS", "ui_behavior", "Health page poll", "How often the health page refreshes.", "int", default=15, minimum=5, maximum=3600, unit="s",
       used_in=["frontend/src/routes/health.tsx"]),
]

# ---------------------------------------------------------------------- effects (min, max)
EFFECTS: Dict[str, Tuple[str, str]] = {
    "LLM_DEFAULT_TIMEOUT_MS": ("Slow model calls are cut off quickly and fail.", "A stuck model call can hold a step for a long time."),
    "AGENT_SERVER_TOOL_ROUNDS": ("An agent can call built-in tools only once per turn.", "Agents may chain many tool calls, which is slower and costs more."),
    "MODEL_CATALOG_REFRESH_HOURS": ("The model list is never refreshed automatically.", "Deprecations are noticed late."),
    "TOOL_SERVICE_WAIT_SECONDS": ("Start-up does not wait; early requests may fail.", "Start-up can take long when the Tool Service is down."),
    "DECISION_CONCURRENCY": ("Planning runs one decision at a time and is slow.", "Many parallel calls may hit rate limits."),
    "DECISION_HEDGE_SECONDS": ("The fallback model is asked almost at once (more cost).", "A slow model is waited on for a long time."),
    "DECISION_MAX_RETRIES": ("A failed decision fails the build.", "Failures take long to surface."),
    "DECISION_RETRY_BASE_SECONDS": ("Retries follow each other quickly and may hit rate limits.", "Retries wait long."),
    "AGENT_HEDGE_SECONDS": ("Agent calls are duplicated early (more cost).", "A slow agent model is waited on for a long time."),
    "AGENT_CALL_TIMEOUT_SECONDS": ("Long agent calls are cut off.", "A stuck agent call holds the run for a long time."),
    "WORKFLOW_DESIGN_CONCURRENCY": ("Workflows are designed one at a time.", "Many parallel designs may hit rate limits."),
    "AGENT_CREATION_CONCURRENCY": ("Agents are created one at a time.", "Many parallel creations may hit rate limits."),
    "RULE_SELECTION_CONCURRENCY": ("Rules are selected one at a time.", "Many parallel selections may hit rate limits."),
    "TOOL_SYNTHESIS_CONCURRENCY": ("Tools are written one at a time.", "Many parallel tool builds load the Tool Service heavily."),
    "RUN_CONCURRENCY": ("Runs start one at a time.", "Many runs compete for workers and models."),
    "RUN_DECISION_TIMEOUT_SECONDS": ("Decisions inside runs are cut off quickly.", "A stuck decision holds the run for a long time."),
    "REUSE_MIN_CONFIDENCE": ("Almost any similar workflow or agent is reused.", "Nothing is reused; everything is built new."),
    "WORKFLOW_BUILD_AUTO_ATTEMPTS": ("A failing build is not repaired automatically.", "Repairs can take long before a failure is reported."),
    "WORKFLOW_REVIEW_AUTO_TESTS": ("Reviews run no automatic tests.", "Reviews take longer and cost more."),
    "WORKFLOW_DRY_RUN_SCENARIOS": ("One sample scenario is tried.", "Dry runs take long and cost more."),
    "WORKFLOW_DRY_RUN_REPAIRS": ("A failed dry run is not repaired.", "Repairs can take long before a failure is reported."),
    "WORKFLOW_DRY_RUN_TRANSIENT_RETRIES": ("A transient failure fails the dry run.", "Transient failures are retried many times."),
    "AGENT_EVALUATION_TESTS": ("Agents get a single test.", "Agent evaluation is slow and costs more."),
    "HUMAN_REVIEW_TIMEOUT_SECONDS": ("Reviews time out quickly.", "Runs can wait a month for a review."),
    "GOAL_MAX_ITERATIONS": ("No retry toward the goal.", "Many iterations cost time and money."),
    "WORKFLOW_MAX_STEPS": ("Only single-step workflows can be designed.", "Very large workflows are allowed."),
    "WORKFLOW_STEP_TIMEOUT": ("Steps are cut off quickly.", "A stuck step holds the run for a long time."),
    "WORKFLOW_REGISTRATION_WAIT": ("New workflows may be used before a worker loaded them.", "Saving a workflow can wait long for a worker."),
    "WORKFLOW_MAX_VERSIONS": ("Only the latest version is kept.", "Many versions are kept and the database grows."),
    "WORKER_MAX_ACTIVITIES": ("A worker runs one activity at a time.", "A worker runs many activities and needs more memory."),
    "RAG_CHUNK_SIZE": ("Small chunks: precise passages with little context.", "Large chunks: more context, less precise matches."),
    "RAG_IMPORT_CHUNK_OVERLAP": ("Sentences split across chunks can be lost.", "Much duplicated text in the index."),
    "RAG_TOP_K": ("A single passage is returned.", "Many passages fill the model's context."),
    "RAG_DISTANCE_THRESHOLD": ("Only near-identical passages are returned.", "Loosely related passages are returned."),
    "RAG_CHUNK_CHARS": ("Extraction sees little context per call.", "Few, long extraction calls that may time out."),
    "RAG_CHUNK_OVERLAP": ("Relations across chunk borders can be missed.", "Much text is extracted twice."),
    "RAG_MAX_CHUNKS_PER_DOC": ("Only the start of each document is extracted.", "Long documents cost a lot to extract."),
    "RAG_EXTRACTION_CONCURRENCY": ("Extraction runs one chunk at a time.", "Many parallel calls may hit rate limits."),
    "RAG_TEXT_POLL_SECONDS": ("Text is checked for very often.", "Text is noticed late."),
    "RAG_TEXT_POLL_ATTEMPTS": ("Slow documents are given up quickly.", "Failed documents are waited on for long."),
    "EMBED_DIMENSIONS": ("Small vectors: faster, less precise search.", "Large vectors: more precise, more storage."),
    "EMBED_CONCURRENCY": ("Embeddings are made one at a time.", "Many parallel calls may hit rate limits."),
    "KNOWLEDGE_SOURCE_MAX_MB": ("Only small guidance sources are accepted.", "Very large sources are accepted and slow to process."),
    "MODERATION_DEFAULT_THRESHOLD": ("Almost everything in an unlisted category is blocked.", "Unlisted categories are effectively never blocked."),
    "OBSERVABILITY_MAX_ATTR_CHARS": ("Span attributes are cut short.", "Large attributes are kept (offloaded to Cloud Logging)."),
    "OBSERVABILITY_MAX_LOG_LINES": ("No log lines are attached to spans.", "Many log lines per span."),
    "UPLOAD_MAX_MB": ("Only small files can be uploaded.", "Very large uploads are accepted."),
    "PROCESS_DOC_MAX_KB": ("Only short process documents are accepted.", "Very long process documents are accepted."),
    "PROCESS_MATCH_MIN_SCORE": ("Any process matches any goal.", "Processes rarely match."),
    "PROCESS_VIEW_CHARS": ("Decisions see a short summary of the process.", "Decisions see the whole process text (slower, costlier)."),
    "GUIDANCE_PACK_SIZE": ("Little guidance is gathered.", "Much guidance is gathered and ranked."),
    "GUIDANCE_VIEW_SIZE": ("Each decision sees one guidance item.", "Decisions see many items (longer prompts)."),
    "GUIDANCE_VIEW_MIN": ("Decisions may see no guidance.", "Decisions always see many items."),
    "GUIDANCE_GOAL_WEIGHT": ("Similarity to the goal is ignored.", "Goal similarity dominates ranking."),
    "GUIDANCE_PROCESS_WEIGHT": ("The process match is ignored.", "The process match dominates ranking."),
    "GUIDANCE_PROCESS_WORD_WEIGHT": ("Shared process words are ignored.", "Shared process words dominate ranking."),
    "GUIDANCE_PROCESS_WORDS_MAX": ("No process words are counted.", "Many process words are counted."),
    "GUIDANCE_STAGE_WEIGHT": ("The planning stage is ignored.", "The planning stage dominates ranking."),
    "GUIDANCE_STAGE_WORD_WEIGHT": ("Shared stage words are ignored.", "Shared stage words dominate ranking."),
    "GUIDANCE_STAGE_WORDS_MAX": ("No stage words are counted.", "Many stage words are counted."),
    "GUIDANCE_CONDITION_BOOST": ("Matching conditions give no bonus.", "Matching conditions dominate ranking."),
    "VAULT_AUDIT_RETENTION_DAYS": ("Audit records are kept one day.", "Audit records are kept ten years."),
    "VAULT_VERSION_HISTORY": ("No earlier values are kept.", "Many earlier values are kept."),
    "VAULT_DEFAULT_EXPIRY_DAYS": ("New secrets never expire.", "New secrets expire after ten years."),
    "VAULT_ROTATION_REMINDER_DAYS": ("No rotation reminders.", "Rotation reminders after ten years."),
    "INDUSTRY_PACK_SIZE": ("Little industry knowledge is gathered.", "Much industry knowledge is gathered and ranked."),
    "INDUSTRY_VIEW_SIZE": ("Each decision sees one industry item.", "Decisions see many items (longer prompts)."),
    "INDUSTRY_BODY_CHARS": ("Industry items are shown as short summaries.", "Industry items are shown in full (longer prompts)."),
    "INDUSTRY_CODE_ITEMS": ("Code generation gets no industry knowledge.", "Code generation gets many items (longer prompts)."),
    "INDUSTRY_SOURCE_MAX_MB": ("Only small industry sources are accepted.", "Very large sources are accepted and slow to distil."),
    "INDUSTRY_MAX_EXCERPTS": ("Only the first excerpt of a source is read.", "Many excerpts are read (slower, costlier)."),
    "UI_API_TIMEOUT_SECONDS": ("The browser gives up on slow API calls quickly.", "The browser waits long on a stuck call."),
    "UI_HEALTH_POLL_SECONDS": ("The health indicator refreshes very often.", "The health indicator is rarely refreshed."),
    "UI_HEALTH_PAGE_POLL_SECONDS": ("The health page refreshes very often.", "The health page is rarely refreshed."),
}
ROUTE_TIMEOUT_EFFECT = ("The job is cut off quickly and falls back or fails.", "A stuck call holds the build for up to 30 minutes.")

# ---------------------------------------------------------------------- model routes
_EFFORT_LABELS = {"high": "High", "medium": "Medium", "low": "Low", "none": "None", "omit": "Model default (not sent)"}

_ROUTE_JOBS: Dict[str, Tuple[str, str, str]] = {
    "need_normalise": ("Request normaliser (R1)", "Rewrites the user's request as a clear need.", "backend/app/layers/need_layer.py"),
    "policy_gate": ("Policy gate (R2)", "Checks the need against the platform's rules before anything is built.", "backend/app/layers/policy_layer.py"),
    "reuse_resolution": ("Reuse resolution (R3)", "Decides whether an existing workflow or agent already covers the need.", "backend/app/layers/reuse_layer.py"),
    "spec_author": ("Specification author (R4)", "Writes the specification of a new tool or activity.", "backend/app/layers/codegen/spec.py"),
    "spec_revision": ("Specification revision (R5)", "Revises a specification after review feedback.", "backend/app/layers/codegen/spec.py"),
    "capability_gap": ("Capability gap (R6)", "Finds what the platform cannot do yet for a need.", "backend/app/layers/capability_layer.py"),
    "prerequisite_analysis": ("Prerequisite analysis", "Works out the credentials and information a build needs.", "backend/app/build_prereqs/analysis.py"),
    "input_schema": ("Input form", "Designs the input form of a workflow.", "backend/app/workflow_inputs/designer.py"),
    "workflow_revision": ("Workflow revision", "Revises a workflow after review feedback.", "backend/app/layers/workflow/revision.py"),
    "database_query": ("Database query steps",
                       "Writes the one SQL statement a workflow step runs on your connected database, against its real tables, and test-runs it.",
                       "backend/app/layers/workflow/database_layer.py"),
    "argument_wiring": ("Argument wiring", "Connects each step's inputs to earlier outputs.", "backend/app/layers/workflow/wiring.py"),
}

CODE_GUARD_REASON = "Tool and activity code is written by the general reasoning models chosen here, never by the code model."


def _code_guard(role: str) -> Dict[str, object]:
    from app import llm_routes

    if role not in llm_routes.CODE_ROLES:
        return {}
    blocked = list(llm_routes.excluded_code_models())
    return {"exclude_models": blocked, "exclude_reason": CODE_GUARD_REASON} if blocked else {}


def _route_defs() -> List[SettingDef]:
    from app import llm_routes

    out: List[SettingDef] = []
    for role, base in llm_routes._ROUTES.items():
        title, job, where = _ROUTE_JOBS.get(role, (role.replace("_", " ").title(), "", "backend/app/llm_routes.py"))
        prefix = f"ROUTE_{role.upper()}"
        used = [where, "backend/app/llm_routes.py"]
        out.append(_d(f"{prefix}_MODEL", "model_routes", "Model", job, "model", default=base.model, capability="json", group=title, used_in=used, **_code_guard(role)))
        out.append(_d(f"{prefix}_EFFORT", "model_routes", "Reasoning effort", "Thinking effort; 'omit' sends none.", "enum",
                      default=base.reasoning_effort or "omit", options=list(_EFFORT_LABELS), option_labels=dict(_EFFORT_LABELS), group=title, used_in=used))
        out.append(_d(f"{prefix}_TIMEOUT_MS", "model_routes", "Timeout", "Longest one call may take.", "int", default=base.timeout_ms,
                      minimum=5000, maximum=1800000, unit="ms", group=title, used_in=used,
                      low_effect=ROUTE_TIMEOUT_EFFECT[0], high_effect=ROUTE_TIMEOUT_EFFECT[1]))
        out.append(_d(f"{prefix}_FALLBACK", "model_routes", "Fallback model", "Model tried when the main one fails; 'none' disables it.", "model",
                      default=base.fallback_model or "none", allow_none=True, capability="json", group=title, used_in=used, **_code_guard(role)))
    return out


def _with_effects(defs: List[SettingDef]) -> List[SettingDef]:
    out = []
    for d in defs:
        eff = EFFECTS.get(d.key)
        if eff and not (d.low_effect or d.high_effect):
            d = replace(d, low_effect=eff[0], high_effect=eff[1])
        out.append(d)
    return out


def all_defs() -> List[SettingDef]:
    return _with_effects(DEFS + _route_defs())


UI_KEYS: List[str] = [d.key for d in DEFS if d.key.startswith("UI_")]


def find(key: str) -> Optional[SettingDef]:
    for d in all_defs():
        if d.key == key:
            return d
    return None
