"""The three standard pipelines, as ordered chains of single-decision layers grouped into
named stages: ``chat_pipeline`` (build an agent and answer), ``workflow_pipeline`` (plan,
build and verify a workflow) and ``revision_pipeline`` (Refine with AI).

Ordering constraints:

- ``BuildPrerequisitesLayer`` runs before anything can be built, so a build that cannot
  get what it needs stops before spending anything.
- ``CapabilityGapLayer`` runs before tool selection, so synthesised tools are selectable.
- Inventory runs before the facet group, so the five branches share one fetch; the five
  facets never read each other's output, which is what makes them safe to run at once.
- ``LibraryProvisioningLayer`` runs before validation; guardrails and rules come after
  the facets, because they depend on what the agent can do; instructions come last,
  because they express every decision.
- ``IndustryKnowledgeLayer`` sits right after ``KnowledgeContextLayer`` in both
  pipelines, so every decision and every activity's code reads one industry pack.
- Workflow: ``PatternExpansionLayer`` after reuse and before design;
  ``DatabaseQueryLayer`` before ``ActivityGapLayer`` (generated code may not open a
  database connection); ``OversightPlacementLayer`` after topology and before data flow,
  so the review steps it adds get wired. The workflow pipeline is strictly sequential —
  its concurrency is internal to design, activity gap and provisioning.
- Revision: only the intent layer chooses the edits; the proposal layer always runs, so a
  failed request is still recorded.
"""
from app.build_prereqs.layer import BuildPrerequisitesLayer
from app.core.layer import ParallelGroup
from app.core.pipeline import Pipeline
from app.core.stages import Stage
from app.layers.agent import (AgentAssemblyLayer, AgentInventoryLayer, AgentRuleSelectionLayer, CapabilityGapLayer,
                              ConnectorSelectionLayer, GuardrailConfigLayer, IdentityLayer, InstructionAuthoringLayer,
                              LibraryProvisioningLayer, LibrarySelectionLayer, ModelSelectionLayer,
                              RequirementAnalysisLayer, ToolSelectionLayer)
from app.layers.agent.archetype_layer import AgentArchetypeLayer
from app.layers.agent.verification_layers import AgentEvaluationLayer, FacetConsistencyLayer
from app.layers.cleanup_layer import CleanupLayer
from app.layers.execution_layer import ExecutionLayer
from app.layers.industry_knowledge_layer import IndustryKnowledgeLayer
from app.layers.knowledge_context_layer import KnowledgeContextLayer
from app.layers.revision import (RevisionApplyLayer, RevisionCodeFixLayer, RevisionContextLayer, RevisionDiagnosisLayer,
                                 RevisionDiffLayer, RevisionIntentLayer, RevisionNormaliseLayer, RevisionPlanLayer,
                                 RevisionProposalLayer, RevisionRepairLayer, RevisionValidationLayer)
from app.layers.workflow import (ActivityGapLayer, AgentDesignLayer, AgentProvisioningLayer, CapabilityReuseLayer,
                                 DataFlowLayer, ExecutionModeLayer, GoalDecompositionLayer, InputSchemaLayer,
                                 ResourceInventoryLayer, StepTopologyLayer, WorkflowAgentRulesLayer,
                                 WorkflowCompilationLayer, WorkflowGuardrailLayer, WorkflowPersistenceLayer,
                                 WorkflowRegistrationLayer, WorkflowReviewLayer, WorkflowRuleSelectionLayer,
                                 WorkflowValidationLayer)
from app.layers.workflow.data_contract_layer import DataContractLayer
from app.layers.workflow.database_layer import DatabaseQueryLayer
from app.layers.workflow.oversight_layer import OversightPlacementLayer
from app.layers.workflow.pattern_expansion_layer import PatternExpansionLayer
from app.layers.workflow.verify_layers import ScenarioDesignLayer, WorkflowDryRunLayer

# --------------------------------------------------------------------------- agent chat
chat_pipeline = Pipeline("agent_chat")
chat_pipeline.add(CleanupLayer())
chat_pipeline.add(Stage("understand", "Understand the request",
                        "Read what is being asked and check the build can get what it needs.",
                        [RequirementAnalysisLayer(), BuildPrerequisitesLayer("agent")]))
chat_pipeline.add(Stage("equip", "Build missing tools",
                        "Synthesise any tool the request needs that does not exist yet.",
                        [CapabilityGapLayer()]))
chat_pipeline.add(Stage("ground", "Gather what it can use",
                        "Collect the tools, connectors, libraries and knowledge on offer.",
                        [AgentInventoryLayer(), KnowledgeContextLayer("agent"), IndustryKnowledgeLayer("agent"),
                         AgentArchetypeLayer("agent")]))
chat_pipeline.add(Stage("design", "Design the agent",
                        "Decide each facet of the agent, then check they agree.",
                        [ParallelGroup("agent_facets", [ToolSelectionLayer(), ConnectorSelectionLayer(),
                                                        LibrarySelectionLayer(), ModelSelectionLayer(),
                                                        IdentityLayer()],
                                       label="Decide tools, connectors, libraries, model and identity"),
                         FacetConsistencyLayer()]))
chat_pipeline.add(Stage("govern", "Provision and govern",
                        "Create its libraries and set its guardrails and rules.",
                        [LibraryProvisioningLayer(), GuardrailConfigLayer(), AgentRuleSelectionLayer()]))
chat_pipeline.add(Stage("author", "Write and create",
                        "Write the instructions and create the agent.",
                        [InstructionAuthoringLayer(), AgentAssemblyLayer()]))
chat_pipeline.add(Stage("verify", "Test the agent",
                        "Try the agent on test questions and revise it if it falls short.",
                        [AgentEvaluationLayer()]))
chat_pipeline.add(Stage("answer", "Answer",
                        "Run the agent on the request.",
                        [ExecutionLayer()]))

# --------------------------------------------------------------------------- workflow design
workflow_pipeline = Pipeline("workflow_design")
workflow_pipeline.add(Stage("understand", "Understand the goal",
                            "See what exists, read the process knowledge and break the goal into steps.",
                            [ResourceInventoryLayer(), KnowledgeContextLayer("workflow"),
                             IndustryKnowledgeLayer("workflow"), GoalDecompositionLayer(), ExecutionModeLayer()]))
workflow_pipeline.add(Stage("contract", "Agree the data",
                            "Fix what each step takes in and hands on.",
                            [DataContractLayer()]))
workflow_pipeline.add(Stage("plan", "Plan the build",
                            "Choose agent roles, check prerequisites, reuse what exists and expand patterns.",
                            [AgentArchetypeLayer("workflow"), BuildPrerequisitesLayer("workflow"),
                             CapabilityReuseLayer(), PatternExpansionLayer()]))
workflow_pipeline.add(Stage("build", "Build the parts",
                            "Bind database queries, build missing activities and design and create the agents.",
                            [DatabaseQueryLayer(), ActivityGapLayer(), AgentDesignLayer(), WorkflowAgentRulesLayer(),
                             AgentProvisioningLayer()]))
workflow_pipeline.add(Stage("assemble", "Assemble the workflow",
                            "Link the steps, place human oversight, wire the data and define the run inputs.",
                            [StepTopologyLayer(), OversightPlacementLayer(), DataFlowLayer(), InputSchemaLayer()]))
workflow_pipeline.add(Stage("govern", "Govern",
                            "Set the workflow's guardrails and rules.",
                            [WorkflowGuardrailLayer(), WorkflowRuleSelectionLayer()]))
workflow_pipeline.add(Stage("check", "Check and save",
                            "Validate the workflow, save it and compile it.",
                            [WorkflowValidationLayer(), WorkflowPersistenceLayer(), WorkflowCompilationLayer()]))
workflow_pipeline.add(Stage("verify", "Test the workflow",
                            "Design test scenarios and dry-run them, repairing what fails.",
                            [ScenarioDesignLayer(), WorkflowDryRunLayer()]))
workflow_pipeline.add(Stage("deliver", "Deliver",
                            "Review the result and register it to run.",
                            [WorkflowReviewLayer(), WorkflowRegistrationLayer()]))

# --------------------------------------------------------------------------- workflow revision
revision_pipeline = Pipeline("workflow_revision")
for _layer in (RevisionContextLayer(), RevisionDiagnosisLayer(), RevisionIntentLayer(), RevisionPlanLayer(),
               RevisionApplyLayer(), RevisionNormaliseLayer(), RevisionValidationLayer(), RevisionRepairLayer(),
               RevisionCodeFixLayer(), RevisionDiffLayer(), RevisionProposalLayer()):
    revision_pipeline.add(_layer)
del _layer

__all__ = ["chat_pipeline", "workflow_pipeline", "revision_pipeline"]
