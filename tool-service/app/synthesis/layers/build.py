"""G4 Generate, G5 Verify, G6 Diagnose and repair, G7 Oracle arbitration.

One loop that decides what to do next by fault class:
- code      → repair (or a fresh restart when the same failure repeats);
- harness   → abort: the code was never fairly tested;
- spec      → back to the caller;
- transport → the model is unavailable.

A first failure always gets its repair, even past the deadline, because one
slow model call can use the whole budget. The oracle computes rather than
recalls, and is never shown the candidate.
"""
from __future__ import annotations

import copy
import json
import time
from typing import Any

from app import llm, metrics
from app.config import settings
from app.llm.client import strip_fences
from app.synthesis.layers.base import Layer, Next, SynthesisContext
from app.synthesis.prompts import oracle as oracle_prompt
from app.synthesis.prompts.repair import fresh_summary, repair_request
from app.synthesis.sandbox import SandboxOptions, run_in_sandbox
from app.synthesis.spec import Candidate, Verdict
from app.synthesis.verifiers import values_match, verify_candidate, verify_static

_ROLE_BY_MODE = {"generate": "codegen", "repair": "repair", "fresh": "codegen_fresh"}
MIN_ATTEMPTS = 2


# ── helpers ─────────────────────────────────────────────────────────────


def _short(value: Any, limit: int = 300) -> str:
    try:
        text = json.dumps(value, default=repr, sort_keys=True)
    except (TypeError, ValueError):
        text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _project(value: Any, shape: Any) -> Any:
    """Keep only the parts of `value` that the example `shape` states."""
    if isinstance(shape, dict) and isinstance(value, dict):
        return {k: _project(value.get(k), v) for k, v in shape.items() if k in value}
    if isinstance(shape, list) and isinstance(value, list) and len(shape) == len(value):
        return [_project(v, s) for v, s in zip(value, shape)]
    return value


def _merge(expected: Any, reference: Any) -> Any:
    """The example with the reference's values written over the keys it states."""
    if isinstance(expected, dict) and isinstance(reference, dict):
        return {k: (_merge(v, reference[k]) if k in reference else v) for k, v in expected.items()}
    if isinstance(expected, list) and isinstance(reference, list) and len(expected) == len(reference):
        return [_merge(e, r) for e, r in zip(expected, reference)]
    return copy.deepcopy(reference)


def _failing_cases(verdict: Verdict | None) -> str:
    if verdict is None:
        return "nothing was verified"
    failing = [c for c in verdict.cases if not c.ok]
    if not failing:
        first = next((ln for ln in (verdict.diagnostic or "").splitlines() if ln.strip()), "")
        return _short(first, 300) if first else verdict.stage
    parts = [f"{c.case_id} ({_short(c.detail, 300)})" for c in failing[:5]]
    more = f" and {len(failing) - 5} more" if len(failing) > 5 else ""
    return "; ".join(parts) + more


def _summary(verdict: Verdict) -> str:
    return f"{verdict.stage}: {verdict.cases_passed}/{len(verdict.cases)} case(s) passed"


def _better(a: Verdict, b: Verdict | None) -> bool:
    if b is None:
        return True
    if a.ok != b.ok:
        return a.ok
    return a.cases_passed > b.cases_passed


def _report(ctx: SynthesisContext) -> dict[str, Any]:
    verdict = ctx.verdict if (ctx.verdict and ctx.verdict.ok) else (ctx.best_verdict or ctx.verdict)
    cases = []
    for c in (verdict.cases if verdict else []):
        d = c.to_dict()
        d["detail"] = (d.get("detail") or "")[:1500]
        cases.append(d)
    cand = ctx.candidate
    return {
        "history": cand.history() if cand else [],
        "model": cand.model if cand else "",
        "attempts": len(cand.attempts) if cand else 0,
        "cases": cases,
        "weak_plan": bool(ctx.plan.weak) if ctx.plan else False,
        "arbitration": list(ctx.arbitration),
        "corrected_examples": list(ctx.corrections),
        "request_hash": ctx.spec_hash,
        "warnings": list(ctx.warnings),
        "elapsed_seconds": round(time.monotonic() - ctx.started, 2),
    }


report_of = _report


# ── the loop ────────────────────────────────────────────────────────────


class BuildLoopLayer(Layer):
    name = "build"
    label = "Generate and verify the code"

    def process(self, ctx: SynthesisContext, next: Next) -> None:  # noqa: A002
        spec, profile = ctx.spec, ctx.profile
        system = {"role": "system", "content": profile.system_prompt(spec, ctx.plan)}
        task = {"role": "user", "content": profile.user_prompt(spec)}
        messages: list[dict[str, Any]] = [system, task]
        mode = "generate"
        ctx.candidate = Candidate(code="")
        max_attempts = max(1, int(settings.TOOL_SYNTHESIS_MAX_ATTEMPTS))
        last_sig: str | None = None
        stopped = False
        attempt = 0
        verdict: Verdict | None = None

        while attempt < max_attempts:
            if attempt >= MIN_ATTEMPTS and ctx.seconds_left() <= 0:
                stopped = True
                break
            attempt += 1
            role = _ROLE_BY_MODE[mode]
            ctx.emit("attempt", f"attempt {attempt}: {mode}", {"attempt": attempt, "mode": mode, "role": role})
            try:
                text, model = llm.complete(role, messages)
            except llm.LLMUnavailable as e:
                metrics.incr("synthesis.fault.transport")
                ctx.finish("failed", f"Code model unavailable: {e}", fault="transport", report=_report(ctx))
                return
            code = strip_fences(text or "")
            if not code.strip():
                verdict = Verdict(ok=False, stage="static", diagnostic="The model returned no code.", fault="code")
            else:
                verdict = verify_candidate(spec, profile, ctx.plan, code)
            tested = verdict.repaired_code or code
            self._record(ctx, tested, verdict, model)

            if verdict.ok:
                self._passed(ctx, attempt)
                next(ctx)
                return
            metrics.incr(f"synthesis.fault.{verdict.fault}")
            if verdict.fault == "harness":
                ctx.finish(
                    "failed",
                    f"The {verdict.stage} harness failed, so the code was never fairly tested: {verdict.diagnostic}",
                    fault="harness", report=_report(ctx),
                )
                return

            if (
                profile.arbitrates
                and settings.ORACLE_ARBITRATION
                and verdict.stage == "example_mismatch"
                and verdict.mismatches
                and spec.kind == "pure"
            ):
                outcome = self._arbitrate(ctx, verdict.mismatches)
                if outcome["kind"] == "spec":
                    ctx.finish("spec_invalid", "A worked example appears to be wrong: " + outcome["message"],
                               fault="spec", report=_report(ctx))
                    return
                if outcome["kind"] == "corrected":
                    ctx.emit("oracle", "re-verifying the same code against the corrected examples")
                    verdict = verify_candidate(spec, profile, ctx.plan, tested)
                    tested = verdict.repaired_code or tested
                    self._record(ctx, tested, verdict, model)
                    if verdict.ok:
                        self._passed(ctx, attempt)
                        next(ctx)
                        return
                if outcome.get("evidence"):
                    verdict.diagnostic = (verdict.diagnostic or "") + "\n\n" + outcome["evidence"]

            sig = verdict.signature()
            if sig == last_sig:
                mode = "fresh"
                ctx.emit("repair", "the same failure repeated — restarting from the specification")
                messages = [system, {"role": "user", "content": task["content"] + "\n\n" + fresh_summary(ctx.candidate)}]
            else:
                mode = "repair"
                ctx.emit("repair", _summary(verdict), {"stage": verdict.stage})
                messages = [system, task, {"role": "assistant", "content": tested},
                            {"role": "user", "content": repair_request(spec, verdict)}]
            last_sig = sig

        metrics.incr(f"synthesis.{spec.purpose}.exhausted")
        last_stage = verdict.stage if verdict else "none"
        msg = f"Verification failed after {attempt} attempt(s) (last stage: {last_stage}"
        if stopped:
            msg += f"; stopped: the {settings.SYNTHESIS_WALL_CLOCK_SECONDS}s time budget was used up"
        msg += "). Failing: " + _failing_cases(verdict)
        ctx.finish("failed", msg, fault="code", best_code=ctx.best_code, report=_report(ctx))

    # ── bookkeeping ──

    @staticmethod
    def _record(ctx: SynthesisContext, code: str, verdict: Verdict, model: str) -> None:
        ctx.candidate.code = code
        ctx.candidate.model = model or ctx.candidate.model
        ctx.candidate.record(verdict, model)
        ctx.verdict = verdict
        if _better(verdict, ctx.best_verdict):
            ctx.best_verdict = verdict
            ctx.best_code = code

    @staticmethod
    def _passed(ctx: SynthesisContext, attempt: int) -> None:
        ctx.best_code = ctx.candidate.code
        ctx.best_verdict = ctx.verdict
        metrics.incr(f"synthesis.{ctx.spec.purpose}.verified")
        metrics.observe("synthesis.attempts", attempt)
        if attempt == 1:
            metrics.incr("synthesis.first_pass")
        ctx.emit("verified", f"verified on attempt {attempt}", {"attempt": attempt})

    # ── G7 oracle ──

    def _reference_outputs(self, ctx: SynthesisContext) -> dict[str, Any]:
        if ctx.reference_outputs is not None:
            return ctx.reference_outputs
        ctx.reference_outputs = {}
        spec = ctx.spec
        ctx.emit("oracle", "writing an independent reference implementation")
        messages = [
            {"role": "system", "content": oracle_prompt.SYSTEM},
            {"role": "user", "content": oracle_prompt.user(spec)},
        ]
        try:
            text, model = llm.complete("arbiter", messages)
        except llm.LLMUnavailable as e:
            ctx.emit("oracle", f"reference unavailable: {e}")
            ctx.arbitration.append({"reference": "unavailable", "error": str(e)[:300]})
            return ctx.reference_outputs
        static = verify_static(strip_fences(text or ""))
        if not static.ok:
            ctx.emit("oracle", "the reference implementation failed its static checks")
            ctx.arbitration.append({"reference": "invalid", "model": model, "error": static.diagnostic[:300]})
            return ctx.reference_outputs
        cases = [{"id": f"example_{i}", "input": ex.input} for i, ex in enumerate(spec.examples, 1)]
        run = run_in_sandbox(static.repaired_code or "", cases, SandboxOptions(block_network=True))
        outputs: dict[str, Any] = {}
        for r in run.results:
            res = r.get("result")
            if not r.get("raised") and isinstance(res, dict) and res.get("status") == "success":
                outputs[str(r.get("id"))] = res.get("data")
        ctx.reference_outputs = outputs
        ctx.arbitration.append({"reference": "ran", "model": model, "cases": len(outputs)})
        return outputs

    def _arbitrate(self, ctx: SynthesisContext, mismatches: list[dict[str, Any]]) -> dict[str, Any]:
        refs = self._reference_outputs(ctx)
        spec = ctx.spec
        evidence: list[str] = []
        spec_issues: list[str] = []
        corrected = False
        for m in mismatches:
            cid = str(m.get("case_id"))
            if cid not in refs:
                continue
            expected, actual = m.get("expected"), m.get("actual")
            ref = _project(refs[cid], expected)
            ref_is_example = values_match(expected, refs[cid]) is None
            ref_is_code = values_match(ref, actual) is None
            if ref_is_example:
                evidence.append(
                    f"An independent reference implementation agrees with the worked example for {cid}: "
                    f"expected {_short(expected)}; your code returned {_short(actual)}. The code is wrong."
                )
                ctx.arbitration.append({"case_id": cid, "decision": "code_wrong"})
            elif ref_is_code:
                now = _merge(expected, ref)
                if settings.ORACLE_AUTOCORRECT and cid.startswith("example_"):
                    idx = int(cid.split("_", 1)[1]) - 1
                    if 0 <= idx < len(spec.examples):
                        spec.examples[idx].output = now
                    for case in ctx.plan.cases if ctx.plan else []:
                        if case.case_id == cid:
                            case.expected = now
                    ctx.corrections.append({"case_id": cid, "was": expected, "now": now})
                    w = (f"worked example {cid} corrected: expected {_short(expected)} → {_short(now)} "
                         "(an independent reference implementation and the generated code agree)")
                    ctx.warnings.append(w)
                    ctx.emit("oracle", w)
                    ctx.arbitration.append({"case_id": cid, "decision": "example_corrected"})
                    corrected = True
                else:
                    spec_issues.append(
                        f"{cid} expects {_short(expected)}, but the generated code and an independent reference "
                        f"implementation both compute {_short(now)}."
                    )
                    ctx.arbitration.append({"case_id": cid, "decision": "example_wrong"})
            else:
                spec_issues.append(
                    f"{cid}: the example says {_short(expected)}, the generated code computes {_short(actual)} and an "
                    f"independent reference computes {_short(ref)}. State the method precisely."
                )
                ctx.arbitration.append({"case_id": cid, "decision": "ambiguous"})
        if spec_issues:
            return {"kind": "spec", "message": " ".join(spec_issues)}
        if corrected:
            return {"kind": "corrected", "evidence": "\n".join(evidence)}
        return {"kind": "code" if evidence else "none", "evidence": "\n".join(evidence)}
