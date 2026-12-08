"""V1 static analysis (``verifiers.verify_static``) and the policy's single-source guarantee: the codegen prompt
renders its allowed and forbidden lists from ``synthesis.policy``, which the verifier enforces. The lint and
unused-import fixes need ruff installed (it is in requirements.txt)."""
from __future__ import annotations

import pytest

from app.synthesis import policy
from app.synthesis.prompts import common
from app.synthesis.verifiers import _ruff_cmd, verify_static
from tests.samples import GOOD_GST, UNUSED_IMPORT_GST

needs_ruff = pytest.mark.skipif(_ruff_cmd() is None, reason="ruff is not installed")

RUN = "\n\ndef run(**kwargs) -> dict:\n    return {'status': 'success', 'data': {}}\n"


def test_good_code_passes():
    verdict = verify_static(GOOD_GST)
    assert verdict.ok and verdict.stage == "static" and "def run(**kwargs)" in verdict.repaired_code


@needs_ruff
def test_an_unused_import_is_fixed_not_failed():
    verdict = verify_static(UNUSED_IMPORT_GST)
    assert verdict.ok
    assert "import json" not in verdict.repaired_code and "import statistics" not in verdict.repaired_code


@needs_ruff
def test_an_unused_forbidden_import_is_simply_removed():
    verdict = verify_static("import os" + RUN)
    assert verdict.ok and "import os" not in verdict.repaired_code


@pytest.mark.parametrize("code,problem", [
    ("import subprocess\n\ndef run(**kwargs) -> dict:\n    return {'status': 'success', 'data': subprocess.run}\n",
     "import of 'subprocess' is forbidden"),
    ("from os import path\n\ndef run(**kwargs) -> dict:\n    return {'status': 'success', 'data': path.sep}\n",
     "import of 'os' is forbidden"),
    ("import yaml\n\ndef run(**kwargs) -> dict:\n    return {'status': 'success', 'data': yaml.dump}\n",
     "'yaml' is not in the allowed imports"),
    ("from . import helpers\n\ndef run(**kwargs) -> dict:\n    return {'status': 'success', 'data': helpers}\n",
     "relative imports are not allowed"),
])
def test_forbidden_and_unlisted_modules_are_rejected(code, problem):
    verdict = verify_static(code)
    assert not verdict.ok and verdict.fault == "code" and problem in verdict.diagnostic


@pytest.mark.parametrize("body,problem", [
    ("return eval(kwargs.get('x'))", "calling eval() is forbidden"),
    ("return open('x').read()", "calling open() is forbidden"),
    ("return getattr(kwargs, kwargs.get('name'))", "getattr() with a computed attribute name is forbidden"),
    ("return ().__class__.__bases__", "access to '__bases__' is forbidden"),
    ("return __builtins__", "access to '__builtins__' is forbidden"),
])
def test_forbidden_builtins_and_attributes_are_rejected(body, problem):
    verdict = verify_static(f"def run(**kwargs) -> dict:\n    {body}\n")
    assert not verdict.ok and problem in verdict.diagnostic


def test_the_exception_class_name_is_allowed():
    code = ("def run(**kwargs) -> dict:\n    try:\n        return {'status': 'success', 'data': 1 / 0}\n"
            "    except Exception as e:\n        return {'status': 'error', 'error_type': e.__class__.__name__,"
            " 'message': str(e)}\n")
    assert verify_static(code).ok
    assert verify_static("def run(**kwargs) -> dict:\n    return {'x': getattr(kwargs, 'get')}\n").ok  # constant name


def test_run_must_take_kwargs():
    assert "must accept **kwargs" in verify_static("def run(text):\n    return {}\n").diagnostic
    assert "plain function, not async" in verify_static("async def run(**kwargs):\n    return {}\n").diagnostic
    assert "must define a top-level function" in verify_static("def main(**kwargs):\n    return {}\n").diagnostic


def test_a_main_block_and_top_level_calls_are_rejected():
    verdict = verify_static(GOOD_GST + "\nif __name__ == '__main__':\n    print(run(subtotal=1))\n")
    assert not verdict.ok and "Remove the `if __name__ == ...` block" in verdict.diagnostic
    verdict = verify_static("import json\nprint('loading')" + RUN)
    assert not verdict.ok and "only imports, constants, functions and classes" in verdict.diagnostic


def test_a_syntax_error_is_the_codes_fault():
    verdict = verify_static("def run(**kwargs) -> dict\n    return {}\n")
    assert not verdict.ok and verdict.fault == "code" and verdict.diagnostic.startswith("SyntaxError")


@needs_ruff
def test_an_undefined_name_is_caught_by_lint():
    verdict = verify_static("def run(**kwargs) -> dict:\n    return {'status': 'success', 'data': UNKNOWN_VALUE}\n")
    assert not verdict.ok and verdict.diagnostic.startswith("Lint errors:") and "UNKNOWN_VALUE" in verdict.diagnostic


def test_activities_add_their_own_forbidden_modules():
    code = "import random\n\ndef run(**kwargs) -> dict:\n    return {'status': 'success', 'data': random.random()}\n"
    assert verify_static(code).ok  # an agent tool may
    verdict = verify_static(code, ("random", "uuid", "requests"))
    assert not verdict.ok and "import of 'random' is forbidden" in verdict.diagnostic


def test_the_prompt_is_rendered_from_the_policy():
    text = common.imports_section()
    for name in policy.ALLOWED_STDLIB + policy.FORBIDDEN_MODULES + policy.FORBIDDEN_ATTRIBUTES:
        assert name in text, name
    for name in policy.FORBIDDEN_BUILTINS:
        assert f"{name}()" in text
    for label in policy.ALLOWED_THIRD_PARTY.values():
        assert label in text
    assert not set(policy.ALLOWED_STDLIB) & set(policy.FORBIDDEN_MODULES)
    assert policy.is_allowed_module("xml.etree.ElementTree") and not policy.is_allowed_module("os.path")
