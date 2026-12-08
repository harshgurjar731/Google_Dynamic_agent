"""Workflow revision layers: change a saved workflow from an instruction (Refine with AI)
into a reviewable proposal, never writing to the stored workflow.

The model is asked only which edit operations the instruction means — never for a
definition — and everything after that is deterministic:

Context → Intent → Apply → Normalise → Validation → Diff → Proposal

An edit chosen in the UI arrives with its operations already given, and the intent layer
skips. Once an error is set, or the instruction needs clarifying, the layers pass through;
the proposal layer always runs. (This chain leaves out the diagnosis, plan, repair and
code-fix layers; the real order is in ``app/layers/__init__.py``.)
"""
from app.layers.revision.apply_layers import RevisionApplyLayer, RevisionNormaliseLayer
from app.layers.revision.context_layer import RevisionContextLayer
from app.layers.revision.fix_layers import RevisionCodeFixLayer, RevisionDiagnosisLayer, RevisionPlanLayer
from app.layers.revision.intent_layer import RevisionIntentLayer
from app.layers.revision.repair_layer import RevisionRepairLayer
from app.layers.revision.review_layers import RevisionDiffLayer, RevisionProposalLayer, RevisionValidationLayer

__all__ = [
    "RevisionCodeFixLayer", "RevisionDiagnosisLayer", "RevisionPlanLayer", "RevisionContextLayer",
    "RevisionIntentLayer", "RevisionApplyLayer", "RevisionNormaliseLayer", "RevisionValidationLayer",
    "RevisionRepairLayer", "RevisionDiffLayer", "RevisionProposalLayer",
]
