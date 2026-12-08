"""Synthesis prompts.

- common   — sections both profiles share (prime directive, file structure,
             envelope, validation, robustness, HTTP rules, imports) and the
             spec / test-plan / instructions / feedback renderers.
- tool     — G4 codegen prompts for agent tools (loose inputs, readable data).
- activity — G4 codegen prompts for workflow activities (exact, deterministic).
- repair   — G6 repair and fresh-restart prompts (quote the evidence in full).
- testplan — G3 realistic, schema-valid inputs.
- oracle   — G7 independent reference implementation, never shown the candidate.

Prompts are built by concatenation, not ``str.format``, so braces in examples
need no escaping.
"""
