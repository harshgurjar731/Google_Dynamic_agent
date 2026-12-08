"""End-to-end planner benchmark.

Plans five reference goals with the real workflow pipeline and models (review auto-accepted,
Verify dry run on), scores each plan, and by default rolls back everything the plan created.
Run it whenever a planning prompt, layer or model route changes::

    cd backend
    python -m evals.planner_benchmark                       # all goals, cleaned up
    python -m evals.planner_benchmark --goal sme_equipment_finance --keep
    python -m evals.planner_benchmark --out report.json

It uses real Google Cloud calls, the configured database and the Tool Service, costs real
tokens, and is not part of pytest or CI. Results are nondeterministic.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from typing import Any, Dict, List, Optional

GOALS: Dict[str, str] = {
    "sme_equipment_finance": (
        "Assess equipment finance applications from small businesses. Require a 10% deposit, compute the debt "
        "service coverage ratio (DSCR) and loan-to-value (LTV) from the submitted financials and the equipment "
        "value, refer any application above £250,000 to a credit officer for review, and produce a decision letter "
        "that is checked by moderation before it is sent."
    ),
    "insurance_claim_triage": (
        "Triage incoming insurance claims: check the policy is active and covers the reported loss, score the fraud "
        "risk, route high-risk or high-value claims to an adjuster for review, and send the claimant an "
        "acknowledgement with the next steps."
    ),
    "invoice_processing": (
        "Process supplier invoices: extract the header and line items, match them to the purchase order within a 2% "
        "tolerance, check the VAT calculation, route mismatches to accounts payable for approval, and post "
        "approved invoices for payment."
    ),
    "kyc_onboarding": (
        "Onboard new business customers for KYC: verify the company and its directors, screen everyone against "
        "sanctions and PEP lists, assign a low, medium or high risk level, require enhanced due diligence for high "
        "risk, and record the onboarding decision with its reasons."
    ),
    "it_incident_routing": (
        "Route IT incidents: classify each incident's priority and service, assign it to the right support team, "
        "track the SLA for its priority, escalate P1 incidents to the on-call manager immediately, and notify the "
        "reporter of the assignment."
    ),
}


def _get(obj: Any, key: str, default: Any = None) -> Any:
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def score(ctx: Any) -> Dict[str, Any]:
    """Scores a finished workflow-planning context."""
    from app.core.stages import REWIND_COUNT_KEY
    from app.layers.workflow.data_contract_layer import check_contract
    from app.layers.workflow.finalize_layers import _DEFINITION_KEY, VALIDATION_FAILED_KEY
    from app.layers.workflow.verify_layers import RESULT_KEY

    meta: Dict[str, Any] = getattr(ctx, "metadata", None) or {}
    spec = getattr(ctx, "workflow_spec", None)
    contract = _get(spec, "data_contract") if spec is not None else None
    capabilities = (_get(spec, "capabilities") or []) if spec is not None else []
    contract_ok = bool(contract) and not check_contract(contract, capabilities)

    definition = meta.get(_DEFINITION_KEY) or (_get(spec, "definition") if spec is not None else None)
    valid = definition is not None and not meta.get(VALIDATION_FAILED_KEY)

    dry_run: Dict[str, Any] = meta.get(RESULT_KEY) or {}
    scenarios = [
        {"name": s.get("name"), "passed": bool(s.get("passed")), "problems": list(s.get("problems") or [])[:3]}
        for s in dry_run.get("scenarios") or []
    ]
    self_repairs = 0
    for ev in getattr(ctx, "events", None) or []:
        if _get(ev, "event") != "sublayer":
            continue
        sub_id = str((_get(ev, "data") or {}).get("id") or "")
        # Repair rounds are emitted as `repair_<n>` or `repair:<n>`.
        if sub_id.startswith("repair_") or sub_id.startswith("repair:"):
            self_repairs += 1
    steps = _get(definition, "steps") if definition is not None else None
    return {
        "error": getattr(ctx, "error", None),
        "contract": contract_ok,
        "valid": valid,
        "dry_run": bool(dry_run.get("passed")),
        "scenarios": scenarios,
        "self_repairs": self_repairs,
        "unresolved_checks": meta.get("unresolved_postconditions") or {},
        "rewinds": int(meta.get(REWIND_COUNT_KEY) or 0),
        # Every dry-run round after the first follows an applied repair; undone repairs do not count.
        "repairs": max(0, int(dry_run.get("rounds") or 0) - 1 - int(dry_run.get("rolled_back") or 0)),
        "steps": len(steps or []),
    }


async def plan(goal: str, keep: bool = False, client: Any = None) -> Dict[str, Any]:
    """Plans one goal through the real pipeline, scores it and (unless ``keep``) rolls it back."""
    from app.core.context import PipelineContext
    from app.layers import workflow_pipeline
    from app.layers.workflow import plan_control

    if client is None:
        from app.providers import platform_client

        client = platform_client()
    ctx = PipelineContext(query=goal, client=client)
    started = time.monotonic()
    try:
        await workflow_pipeline.execute(ctx)
    except Exception as exc:  # noqa: BLE001 - the benchmark reports, it does not stop
        ctx.error = ctx.error or f"{type(exc).__name__}: {exc}"
    report = score(ctx)
    report["seconds"] = round(time.monotonic() - started, 1)
    if not keep:
        try:
            report["cleanup"] = await plan_control.roll_back_plan(ctx, "benchmark clean-up")
        except Exception as exc:  # noqa: BLE001
            report["cleanup_error"] = f"{type(exc).__name__}: {exc}"
    return report


def _passed(report: Dict[str, Any]) -> bool:
    return bool(report.get("valid") and report.get("dry_run") and not report.get("error"))


async def _run(goals: List[str], keep: bool) -> Dict[str, Dict[str, Any]]:
    results: Dict[str, Dict[str, Any]] = {}
    for key in goals:
        try:
            results[key] = await plan(GOALS[key], keep=keep)
        except Exception as exc:  # noqa: BLE001 - one goal never stops the others
            results[key] = {"error": f"{type(exc).__name__}: {exc}", "valid": False, "dry_run": False}
    return results


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Plan the reference goals and score the plans.")
    parser.add_argument("--goal", action="append", choices=sorted(GOALS), help="Goal to plan (repeatable).")
    parser.add_argument("--keep", action="store_true", help="Keep what the plans created.")
    parser.add_argument("--out", help="Write the full report as JSON.")
    args = parser.parse_args(argv)

    from app.db_setup import prepare_database

    prepare_database(seed_rules=False)
    goals = args.goal or list(GOALS)
    results = asyncio.run(_run(goals, args.keep))
    for key, r in results.items():
        flag = "PASS" if _passed(r) else "FAIL"
        print(f"{flag} {key}: valid={r.get('valid')} dry_run={r.get('dry_run')} steps={r.get('steps', 0)} "
              f"repairs={r.get('repairs', 0)} rewinds={r.get('rewinds', 0)} {r.get('seconds', '?')}s"
              + (f" error={r['error']}" if r.get("error") else "")
              + (f" cleanup_error={r['cleanup_error']}" if r.get("cleanup_error") else ""))
    passed = sum(1 for r in results.values() if _passed(r))
    print(f"{passed} of {len(results)} goal(s) planned valid and passed their dry run.")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(results, fh, indent=2, default=str)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
