"""The sandbox runner reports which phase failed (the fix for misattributed faults): a module-level error is the
code's fault, never the harness's. Real subprocesses with short timeouts."""
from __future__ import annotations

from app.synthesis.sandbox import SandboxOptions, check_imports, run_in_sandbox
from tests.samples import BROKEN_IMPORT, GOOD_GST


def _cases(*inputs, repeat=False):
    return [{"id": f"c{i}", "input": inp, "repeat": repeat} for i, inp in enumerate(inputs, 1)]


def test_cases_run_and_return_structured_results():
    run = run_in_sandbox(GOOD_GST, _cases({"subtotal": 100}, {"subtotal": -1}, repeat=True))
    assert run.harness_error is None and run.import_error is None and not run.timed_out
    ok, bad = run.by_id["c1"], run.by_id["c2"]
    assert ok["result"] == {"status": "success", "data": {"gst_amount": 18.0, "grand_total": 118.0},
                            "source": "computed"}
    assert ok["raised"] is False and ok["serialisable"] and ok["repeat_equal"] is True
    assert bad["result"]["error_type"] == "validation_error"


def test_a_module_level_error_is_the_codes_fault():
    run = run_in_sandbox(BROKEN_IMPORT, _cases({"subtotal": 1}))
    assert run.harness_error is None and run.results == []
    assert run.import_error.startswith("NameError") and "UNDEFINED_RATE" in run.import_error
    assert "Traceback" in run.import_traceback
    assert "NameError" in check_imports(BROKEN_IMPORT) and check_imports(GOOD_GST) is None
    missing_run = run_in_sandbox("VALUE = 1\n", [])
    assert "defines no callable `run`" in missing_run.import_error


def test_an_exception_in_run_is_reported_per_case():
    code = ("def run(**kwargs) -> dict:\n    if kwargs.get('boom'):\n        raise ValueError('bad row')\n"
            "    return {'status': 'success', 'data': 1}\n")
    run = run_in_sandbox(code, _cases({"boom": True}, {}))
    assert run.by_id["c1"]["raised"] and run.by_id["c1"]["exception"] == "ValueError: bad row"
    assert "Traceback" in run.by_id["c1"]["traceback"] and run.by_id["c2"]["result"]["data"] == 1


def test_printing_inside_a_tool_does_not_corrupt_the_protocol():
    code = ("def run(**kwargs) -> dict:\n    print('debug: working', kwargs)\n"
            "    return {'status': 'success', 'data': 'done'}\n")
    run = run_in_sandbox(code, _cases({"a": 1}))
    entry = run.by_id["c1"]
    assert entry["result"]["data"] == "done" and "debug: working" in entry["stdout"]


def test_a_non_serialisable_result_is_detected():
    code = "def run(**kwargs) -> dict:\n    return {'status': 'success', 'data': {1, 2}}\n"
    entry = run_in_sandbox(code, _cases({})).by_id["c1"]
    assert entry["serialisable"] is False and entry["result"].startswith("{")


def test_a_timeout_names_the_hanging_case():
    code = ("def run(**kwargs) -> dict:\n    while kwargs.get('hang'):\n        pass\n"
            "    return {'status': 'success', 'data': 1}\n")
    run = run_in_sandbox(code, [{"id": "fast", "input": {}}, {"id": "stuck", "input": {"hang": True}}],
                         SandboxOptions(timeout_seconds=4))
    assert run.timed_out and run.hung_case == "stuck"


def test_the_network_is_blocked_for_pure_code():
    code = ("import socket\n\ndef run(**kwargs) -> dict:\n    try:\n"
            "        socket.create_connection(('example.com', 80), timeout=2)\n"
            "        return {'status': 'success', 'data': 'connected'}\n    except OSError as e:\n"
            "        return {'status': 'error', 'error_type': 'network_error', 'message': str(e)}\n")
    entry = run_in_sandbox(code, _cases({}), SandboxOptions(block_network=True)).by_id["c1"]
    assert entry["result"]["error_type"] == "network_error" and "disabled in the sandbox" in entry["result"]["message"]


HTTP_TOOL = '''import requests


def run(**kwargs) -> dict:
    try:
        resp = requests.get("https://api.example.com/rates", params={"base": kwargs.get("base")}, timeout=5)
        resp.raise_for_status()
        return {"status": "success", "data": resp.json(), "secret_seen": bool(kwargs.get("_secrets"))}
    except requests.exceptions.HTTPError as e:
        return {"status": "error", "error_type": "http_error", "message": str(e)}
    except requests.exceptions.RequestException as e:
        return {"status": "error", "error_type": "network_error", "message": str(e)}
'''


def test_the_requests_stub_refuses_without_fixtures_and_answers_with_them():
    refused = run_in_sandbox(HTTP_TOOL, _cases({"base": "GBP"}), SandboxOptions(block_network=False, http_stub=True))
    result = refused.by_id["c1"]["result"]
    assert result["error_type"] == "network_error" and "was not sent" in result["message"]
    fixtures = [{"json": {"GBP": 1.0, "USD": 1.27}}, {"status": 503, "reason": "Service Unavailable"}]
    answered = run_in_sandbox(HTTP_TOOL, _cases({"base": "GBP"}, {"base": "USD"}),
                              SandboxOptions(block_network=False, http_stub=True, fixtures=fixtures))
    assert answered.by_id["c1"]["result"]["data"] == {"GBP": 1.0, "USD": 1.27}
    assert answered.by_id["c2"]["result"]["error_type"] == "http_error" and "503" in answered.by_id["c2"]["result"][
        "message"]


def test_secrets_are_passed_as_a_keyword_argument():
    code = ("def run(**kwargs) -> dict:\n    s = kwargs.get('_secrets') or {}\n"
            "    return {'status': 'success', 'data': sorted(s), 'len': len(s.get('API_TOKEN', ''))}\n")
    entry = run_in_sandbox(code, _cases({}), SandboxOptions(secrets={"API_TOKEN": "sandbox-test-secret"})).by_id["c1"]
    assert entry["result"]["data"] == ["API_TOKEN"] and entry["result"]["len"] == len("sandbox-test-secret")
