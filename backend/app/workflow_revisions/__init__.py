"""Workflow revisions: change a built workflow by saying what should change.

The flow is propose -> review -> apply, and every change records a restorable version.

- A revision is a proposal: instruction, operations, definition, validation and diff.
  Proposing never touches the stored workflow.
- Applying saves it only if the base has not changed since it was proposed, and records
  a version.
- Every change, whether through revisions, the builder or a restore, records a version,
  and any version can be restored.

Modules:
- ``models``: the revision and version tables;
- ``store``: persistence;
- ``operations``: the deterministic edit vocabulary;
- ``diff``: the semantic diff shown to the user;
- ``suggestions``: suggested fixes for validation issues.

The interpretation (instruction -> operations) lives in ``app.layers.revision``; the
orchestration is ``services.workflow_revision_service``.
"""
