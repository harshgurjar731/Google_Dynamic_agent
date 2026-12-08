"""Synthesis: generating verified tools and activities from a specification.

Modules:
- spec            — SynthesisSpec (the contract), Example, Verdict (with fault
                    class), CaseReport, Attempt, Candidate; schema normalisation.
- policy          — the single list of allowed / forbidden imports, built-ins
                    and attributes (prompt and verifier share it).
- profiles        — tool vs activity strategies behind one interface.
- prompts         — codegen, repair, test-plan and oracle prompts.
- testplan        — the cases a candidate must pass, with expectations.
- sandbox         — runs candidate code in a separate limited process.
- sandbox_runner  — the fixed runner script executed by the sandbox.
- verifiers       — the V1–V6 verification ladder.
- layers          — G1 intake, G2 identity, G3 test plan, G4–G7 build loop,
                    G8 review gate, G9 register, G10 publish.
- pipeline        — assembles the layers and runs one job (never raises).
- registry        — persistence, versioning and loading of built tools.
- jobs            — asynchronous, de-duplicated, observable synthesis jobs.

Model calls go through ``app.llm`` by role.
"""
from app.synthesis.spec import Candidate, CodeSpec, SynthesisSpec, Verdict

__all__ = ["SynthesisSpec", "CodeSpec", "Candidate", "Verdict"]
