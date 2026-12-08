"""Run candidate code in a separate, limited process and parse its result.

The child is `sandbox_runner.py` with a stripped environment, resource limits
and, when the service runs as root on POSIX, the unprivileged SANDBOX_USER.
Unverified code never runs in the service interpreter.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import settings

RUNNER_PATH = str(Path(__file__).with_name("sandbox_runner.py"))
MARKER = "@@SANDBOX_RESULT@@"


@dataclass
class SandboxOptions:
    block_network: bool = True
    http_stub: bool = False
    fixtures: list[dict[str, Any]] = field(default_factory=list)
    secrets: dict[str, str] | None = None
    timeout_seconds: float | None = None


@dataclass
class SandboxRun:
    harness_error: str | None = None
    import_error: str | None = None
    import_traceback: str = ""
    timed_out: bool = False
    hung_case: str | None = None
    results: list[dict[str, Any]] = field(default_factory=list)

    @property
    def by_id(self) -> dict[str, dict[str, Any]]:
        return {str(r.get("id")): r for r in self.results}


def _sandbox_env() -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    if os.name == "nt":
        for key in ("SYSTEMROOT", "TEMP", "TMP", "WINDIR"):
            if os.environ.get(key):
                env[key] = os.environ[key]
    return env


def _demote_kwargs() -> dict[str, Any]:
    if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() != 0:
        return {}
    user = settings.SANDBOX_USER
    if not user:
        return {}
    try:
        import pwd

        entry = pwd.getpwnam(user)
    except (ImportError, KeyError):
        return {}
    return {"user": entry.pw_uid, "group": entry.pw_gid}


def _last_case(stderr: str | bytes | None) -> str | None:
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", "replace")
    hung = None
    for line in (stderr or "").splitlines():
        if line.startswith("@@case "):
            hung = line[len("@@case "):].strip()
    return hung


def _parse(proc: subprocess.CompletedProcess) -> SandboxRun:
    stdout = proc.stdout or ""
    line = next((ln for ln in reversed(stdout.splitlines()) if ln.startswith(MARKER)), None)
    if line is None:
        case = _last_case(proc.stderr)
        tail = (proc.stderr or "")[-1500:]
        if case is not None:
            return SandboxRun(
                import_error=(
                    f"The process died while running case {case} (exit {proc.returncode}) "
                    "— often the memory or CPU limit."
                ),
                import_traceback=tail,
                hung_case=case,
            )
        return SandboxRun(harness_error=f"sandbox runner produced no result (exit {proc.returncode}): {tail}")
    try:
        payload = json.loads(line[len(MARKER):])
    except ValueError as e:
        return SandboxRun(harness_error=f"unreadable sandbox result: {e}")
    phase = payload.get("phase")
    if phase == "runner":
        return SandboxRun(harness_error=f"{payload.get('error')}\n{payload.get('traceback', '')}".strip())
    if phase == "import":
        return SandboxRun(import_error=payload.get("error") or "import failed",
                          import_traceback=payload.get("traceback") or "")
    if phase == "cases":
        return SandboxRun(results=list(payload.get("results") or []))
    return SandboxRun(harness_error=f"unknown sandbox phase: {phase!r}")


def run_in_sandbox(code: str, cases: list[dict[str, Any]], options: SandboxOptions | None = None) -> SandboxRun:
    options = options or SandboxOptions()
    timeout = options.timeout_seconds or settings.SANDBOX_TIMEOUT_SECONDS
    demote = _demote_kwargs()
    workdir = tempfile.mkdtemp(prefix="synth_")
    try:
        module_path = os.path.join(workdir, "candidate.py")
        with open(module_path, "w", encoding="utf-8") as fh:
            fh.write(code)
        if demote:
            os.chown(workdir, demote["user"], demote["group"])
            os.chown(module_path, demote["user"], demote["group"])
        payload = {
            "module_path": module_path,
            "cases": cases,
            "block_network": options.block_network,
            "http_stub": options.http_stub,
            "fixtures": options.fixtures,
            "secrets": options.secrets,
            "memory_mb": settings.SANDBOX_MEMORY_MB,
            "cpu_seconds": int(timeout),
        }
        try:
            proc = subprocess.run(
                [sys.executable, "-E", "-B", RUNNER_PATH],
                input=json.dumps(payload, default=str),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=_sandbox_env(),
                cwd=workdir,
                **demote,
            )
        except subprocess.TimeoutExpired as e:
            return SandboxRun(timed_out=True, hung_case=_last_case(e.stderr))
        except OSError as e:
            return SandboxRun(harness_error=f"could not start the sandbox: {e}")
        return _parse(proc)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def check_imports(code: str) -> str | None:
    """None when the module loads in the sandbox, else the problem text."""
    run = run_in_sandbox(code, [], SandboxOptions(block_network=False, http_stub=True))
    if run.harness_error:
        return run.harness_error
    if run.timed_out:
        return "the module timed out while importing"
    if run.import_error:
        return f"{run.import_error}\n{run.import_traceback}".strip()
    return None
