"""Base classes for the workflow-planning layers.

Both pass straight through once ``ctx.error`` is set, so a failed upstream decision is
not hidden behind an empty plan. The pipeline still walks to the end after an error
(the adapter needs the events); each remaining layer just passes through.
"""
from __future__ import annotations

from typing import Any

from app.core.decision import DecisionLayer
from app.core.layer import Layer


def workflow_ready(ctx: Any) -> bool:
    return getattr(ctx, "error", None) is None and getattr(ctx, "workflow_spec", None) is not None


class WorkflowDecisionLayer(DecisionLayer):
    """One LLM decision in the workflow plan."""

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and workflow_ready(ctx)


class WorkflowStepLayer(Layer):
    """Deterministic work in the workflow plan."""

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and workflow_ready(ctx)
