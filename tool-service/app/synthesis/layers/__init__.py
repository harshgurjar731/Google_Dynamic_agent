"""Synthesis layers.

G1 Intake · G2 Identity · G3 Test plan · G4–G7 Build loop (generate, verify,
repair, oracle) · G8 Review gate · G9 Register · G10 Publish.
"""
from app.synthesis.layers.base import Layer, Pipeline, SynthesisContext
from app.synthesis.layers.build import BuildLoopLayer
from app.synthesis.layers.finalize import PublishLayer, RegisterLayer, ReviewGateLayer
from app.synthesis.layers.intake import IdentityLayer, IntakeLayer
from app.synthesis.layers.planning import TestPlanLayer

__all__ = [
    "Layer", "Pipeline", "SynthesisContext", "IntakeLayer", "IdentityLayer", "TestPlanLayer",
    "BuildLoopLayer", "ReviewGateLayer", "RegisterLayer", "PublishLayer",
]
