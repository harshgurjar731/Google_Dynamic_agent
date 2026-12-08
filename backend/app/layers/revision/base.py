"""Base classes for revision layers that refuse to run once the revision has stopped —
because an error was set or the instruction needs clarifying. Validating or diffing an
unchanged definition after a failure would present "no changes" as if it were a result.
"""
from __future__ import annotations

from typing import Any

from app.core.decision import DecisionLayer
from app.core.layer import Layer


def revision_ready(ctx: Any) -> bool:
    spec = getattr(ctx, "revision_spec", None)
    return getattr(ctx, "error", None) is None and spec is not None and spec.status == "proposed"


class RevisionDecisionLayer(DecisionLayer):
    """One LLM decision in a revision."""

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and revision_ready(ctx)


class RevisionStepLayer(Layer):
    """Deterministic work in a revision."""

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and revision_ready(ctx)
