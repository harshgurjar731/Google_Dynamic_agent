"""The golden evaluation: every spec in ``golden.json`` through the full synthesis pipeline on the real models,
against a throwaway database. Reports per spec and overall (verified, attempts, first-pass rate, failed stages,
wall time), writes ``evals/results/<YYYYmmdd-HHMMSS>.json`` and exits 0 only when everything verified.

Run from ``tool-service/``::

    python evals/run_evals.py
    python evals/run_evals.py --only apply_gst
    python evals/run_evals.py --purpose activity --limit 3
    ROUTE_CODEGEN_MODEL=<model id> python evals/run_evals.py

Nondeterministic and costs real model calls; not part of pytest.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime
from typing import Any, Dict, List

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)


def _isolate() -> None:
    """A temporary database and tools folder; the service root on sys.path and as cwd (so .env is found)."""
    tmp = tempfile.mkdtemp(prefix="tool-evals-")
    os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tmp, "evals.db").replace("\\", "/")
    os.environ["DYNAMIC_TOOLS_DIR"] = os.path.join(tmp, "dynamic_tools")
    os.environ["AUTO_APPROVE_DYNAMIC_TOOLS"] = "true"
    os.makedirs(os.environ["DYNAMIC_TOOLS_DIR"], exist_ok=True)
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    os.chdir(_ROOT)


def _args(argv: List[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run the golden synthesis evaluation on the real models.")
    p.add_argument("--only", action="append", default=[], metavar="NAME", help="Run only this spec (repeatable).")
    p.add_argument("--purpose", choices=("tool", "activity"), help="Run only specs of this purpose.")
    p.add_argument("--limit", type=int, default=0, help="Run at most N specs.")
    return p.parse_args(argv)


def _failed_stages(history: Any) -> List[str]:
    if isinstance(history, list):
        return [a.get("stage", "") for a in history if isinstance(a, dict) and not a.get("ok")]
    return []


def _attempts(report: Dict[str, Any]) -> int:
    history = report.get("history")
    if isinstance(history, list):
        return len(history)
    return str(history or "").count("#")  # a hand-written history string numbers its attempts with '#'


def main(argv: List[str] | None = None) -> int:
    args = _args(sys.argv[1:] if argv is None else argv)
    _isolate()

    from app import metrics
    from app.database import SessionLocal, init_db
    from app.llm.routes import all_routes
    from app.synthesis.pipeline import run_synthesis
    from app.synthesis.spec import SynthesisSpec

    with open(os.path.join(_HERE, "golden.json"), encoding="utf-8") as fh:
        specs = json.load(fh)
    if args.only:
        specs = [s for s in specs if s.get("name") in set(args.only)]
    if args.purpose:
        specs = [s for s in specs if (s.get("purpose") or "tool") == args.purpose]
    if args.limit:
        specs = specs[: args.limit]
    if not specs:
        print("No spec matches the filters.")
        return 2

    init_db()
    rows: List[Dict[str, Any]] = []
    for raw in specs:
        name = raw.get("name")
        print(f"→ {name} …", flush=True)

        def emit(stage: str, message: str, data: Any = None, _name: str = name) -> None:
            if stage in ("attempt", "repair", "verified", "oracle", "warning"):
                print(f"   [{_name}] {stage}: {message}", flush=True)

        t0 = time.monotonic()
        result = run_synthesis(SynthesisSpec.from_request(**raw), SessionLocal, emit)
        seconds = round(time.monotonic() - t0, 1)
        report = result.get("report") or {}
        rows.append({
            "name": name,
            "purpose": raw.get("purpose") or "tool",
            "status": result.get("status"),
            "attempts": _attempts(report),
            "failed_stages": _failed_stages(report.get("history")),
            "seconds": seconds,
            "message": (result.get("message") or "")[:300],
        })

    verified = [r for r in rows if r["status"] in ("approved", "pending_approval")]
    first_pass = [r for r in verified if r["attempts"] == 1]
    summary = {
        "specs": len(rows),
        "verified": len(verified),
        "verified_rate": round(len(verified) / len(rows), 3),
        "first_pass_rate": round(len(first_pass) / len(rows), 3),
        "mean_seconds": round(sum(r["seconds"] for r in rows) / len(rows), 1),
        "routes": {role: {"model": r.model, "effort": r.reasoning_effort, "fallback": r.fallback_model}
                   for role, r in all_routes().items()},
        "metrics": metrics.snapshot() if hasattr(metrics, "snapshot") else {},
    }

    width = max(len(r["name"]) for r in rows)
    print()
    print(f"{'spec'.ljust(width)}  purpose   status            attempts  seconds  failed stages")
    for r in rows:
        print(f"{r['name'].ljust(width)}  {r['purpose']:<8}  {str(r['status']):<16}  {r['attempts']:>8}  "
              f"{r['seconds']:>7}  {', '.join(r['failed_stages']) or '-'}")
    print()
    print(f"verified {summary['verified']}/{summary['specs']} ({summary['verified_rate']:.0%}), "
          f"first pass {summary['first_pass_rate']:.0%}, mean {summary['mean_seconds']} s")

    out_dir = os.path.join(_HERE, "results")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, datetime.now().strftime("%Y%m%d-%H%M%S") + ".json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "rows": rows}, fh, indent=2, default=str)
    print(f"written {out}")
    return 0 if len(verified) == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
