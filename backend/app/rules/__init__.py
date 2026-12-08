"""Rules: what agents and workflows must follow, as configured on the Rules page.

Two separate families: agent rules govern creation, messages, tool calls and answers;
workflow rules govern structure at save and publish time, and each step at run time.

- ``catalog``: every rule type, its checkpoints, enforcements and form fields.
- ``models``: the tables (rules, categories, assignments, events).
- ``schema``: additive column migrations.
- ``store``: CRUD, effective rules, selections and events.
- ``engine``: the checks, as pure functions.
- ``apply``: the agent-creation gate.
- ``runtime``: the rules in force for the running agent / workflow, and recording.
- ``select``: LLM rule selection.
- ``seed``: the recommended starter rules (``seed.yaml``).
"""
