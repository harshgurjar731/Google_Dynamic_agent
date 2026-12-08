"""The code-requirement orchestration package.

It decides whether code needs building and writes the specification it is generated
from and tested against; the tool service decides how to build it and proves it works.

- ``profiles``: tool vs activity authoring rules.
- ``layers``: R1–R8 (normalise, policy gate, reuse, author, contract, pre-flight,
  credentials, submit, smoke, bind).
- ``preflight``: the deterministic checks (R6).
- ``smoke``: the post-build check and rollback (R7b).
- ``pipeline``: the entry points.
"""
from app.layers.codegen.pipeline import resolve_code_need, resolve_code_needs

__all__ = ["resolve_code_need", "resolve_code_needs"]
