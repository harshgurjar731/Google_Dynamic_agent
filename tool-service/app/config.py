"""Tool Service settings (pydantic-settings) from the environment and ``.env``;
overrides saved from the backend's Settings page are applied on top at import.

The defaults assume the Docker layout (database under ``/app/db``); set
``DATABASE_URL`` for local runs. Synthesis runs on the platform project with the
platform credentials (ADC); the Tool Service never uses workspace credentials.
"""
from __future__ import annotations

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Google Cloud
    GOOGLE_CLOUD_PROJECT: str = ""
    GOOGLE_GENAI_LOCATION: str = "global"
    GOOGLE_APPLICATION_CREDENTIALS: str = ""  # unset on the VM: the attached service account is used
    # Retired: models are chosen per role in llm/routes.py. Kept so old .env files load.
    CODING_MODEL: str = ""
    CODE_ROUTE_BLOCKED_MODELS: str = ""

    # Backend (internal API)
    BACKEND_INTERNAL_URL: str = "http://backend:8000"
    INTERNAL_API_TOKEN: str = ""

    # Synthesis
    TOOL_MODEL_MAX_ATTEMPTS: int = 3
    TOOL_MODEL_HEDGE_SECONDS: int = 600
    TOOL_SYNTHESIS_MAX_ATTEMPTS: int = 4
    SYNTHESIS_WALL_CLOCK_SECONDS: int = 7200
    SYNTHESIS_WORKERS: int = 7
    SYNTHESIZE_WAIT_SECONDS: int = 150

    # Activity checks
    STRICT_ACTIVITY_SPEC: bool = True
    ORACLE_ARBITRATION: bool = True
    ORACLE_AUTOCORRECT: bool = True

    # Safety
    AUTO_APPROVE_DYNAMIC_TOOLS: bool = True

    # Runtime
    TOOL_RUNTIME_FALLBACK: bool = False
    SECRETS_ALLOWLIST: str = ""

    # Sandbox
    SANDBOX_TIMEOUT_SECONDS: int = 153
    SANDBOX_MEMORY_MB: int = 3202
    SANDBOX_USER: str = "sandboxuser"
    DYNAMIC_TOOLS_DIR: str = "dynamic_tools"

    # Database
    DATABASE_URL: str = "sqlite:////app/db/tool_service.db"

    # MCP
    MCP_SERVERS_ENABLED: bool = False
    MCP_REGISTRY_PATH: str = "db/mcp_registry.json"
    TOOL_SERVICE_CONNECTOR_ID: str = ""

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"

    @property
    def secrets_allowlist(self) -> set[str]:
        return {s.strip() for s in (self.SECRETS_ALLOWLIST or "").split(",") if s.strip()}

    @property
    def code_route_blocked_models(self) -> list[str]:
        return [m.strip() for m in (self.CODE_ROUTE_BLOCKED_MODELS or "").split(",") if m.strip()]


settings = Settings()

from app.runtime_settings import apply_overrides  # noqa: E402

apply_overrides(settings)
