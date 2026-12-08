"""Agent-orchestration decision layers, one decision each (they replace the old single
``AgentResolverLayer``). The chain:

1. RequirementAnalysis
2. CapabilityGap
3. AgentInventory (no LLM)
4. The concurrent ``agent_facets``: Tool, Connector, Library, Model, Identity
5. LibraryProvisioning (no LLM)
6. GuardrailConfig
7. AgentRuleSelection
8. InstructionAuthoring
9. AgentAssembly (no LLM)

This chain predates the archetype, knowledge-context, consistency and evaluation layers;
the authoritative order is in ``app/layers/__init__.py``. The archetype, verification and
facet-consistency layers are imported from their modules directly.
"""
from app.layers.agent.assembly_layer import AgentAssemblyLayer
from app.layers.agent.capability_gap_layer import CapabilityGapLayer
from app.layers.agent.facets import (ConnectorSelectionLayer, IdentityLayer, LibrarySelectionLayer,
                                     ModelSelectionLayer, ToolSelectionLayer)
from app.layers.agent.guardrail_layer import GuardrailConfigLayer
from app.layers.agent.instruction_layer import InstructionAuthoringLayer
from app.layers.agent.inventory_layer import AgentInventoryLayer
from app.layers.agent.library_provisioning_layer import LibraryProvisioningLayer
from app.layers.agent.requirement_layer import RequirementAnalysisLayer
from app.layers.agent.rule_selection_layer import AgentRuleSelectionLayer

__all__ = [
    "AgentRuleSelectionLayer", "RequirementAnalysisLayer", "CapabilityGapLayer", "AgentInventoryLayer",
    "ToolSelectionLayer", "ConnectorSelectionLayer", "LibrarySelectionLayer", "ModelSelectionLayer", "IdentityLayer",
    "LibraryProvisioningLayer", "GuardrailConfigLayer", "InstructionAuthoringLayer", "AgentAssemblyLayer",
]
