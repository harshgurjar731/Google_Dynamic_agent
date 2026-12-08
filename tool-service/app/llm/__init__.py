"""The Tool Service's LLM access. Every model call goes through ``complete``,
addressed by a role ("codegen", "repair", "arbiter", ...) that resolves to a
``ModelRoute`` (model, reasoning effort, timeout, fallback). Choosing a different
model for a job is a configuration change, not a code change."""
from app.llm.client import LLMUnavailable, complete, complete_json
from app.llm.routes import ModelRoute, route_for

__all__ = ["complete", "complete_json", "LLMUnavailable", "ModelRoute", "route_for"]
