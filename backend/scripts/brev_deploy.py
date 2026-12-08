"""Run a compiled workflow's Temporal worker on an NVIDIA Brev VM, end to end.

Creates (or starts) the Brev instance, prepares it (Docker, Compose), registers it as
the Remote Server ``brev-<instance>`` through the backend API and deploys the workflow
package with the app's own deploy endpoint. Run where the Brev CLI is installed and
logged in (or BREV_TOKEN is set), e.g. in the backend container built with
WITH_BREV_CLI=true:

    docker compose -f deploy/docker-compose.yml exec backend python scripts/brev_deploy.py \\
        up <workflow_name> --email you@example.com --temporal-address mdat.example.com:7233
    python scripts/brev_deploy.py stop   [--instance wf-worker]
    python scripts/brev_deploy.py delete [--instance wf-worker] --email you@example.com

Environment:
    MDAT_PASSWORD            password for --email (asked for when unset)
    BREV_TOKEN               optional `brev login --token`
    GOOGLE_SA_JSON_B64       service-account key for the worker (base64 of the JSON key);
                             else base64 of the file at GOOGLE_APPLICATION_CREDENTIALS
    GOOGLE_CLOUD_PROJECT, TEMPORAL_NAMESPACE   copied to the worker
    WORKER_TEMPORAL_TLS_CERT / _KEY / _CA       the worker's mTLS certificate (base64, from
                             deploy/gcp/temporal/issue-worker-cert.sh), sent as TEMPORAL_TLS_*
    BREV_WSL_DISTRO, BREV_NATIVE                how the Brev CLI is run (see app.remote_servers.brev)

The worker must use the backend's Temporal namespace and task queue (DEPLOYMENT_NAME),
or executions never reach the VM. Secret values are never printed.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.remote_servers import brev  # no app imports inside

POLL_START_SECONDS = 1800
SESSION_COOKIE = "mdat_session"


def die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


# --------------------------------------------------------------------------- Brev
def ensure_running(name: str, create_args: str) -> bool:
    token = os.environ.get("BREV_TOKEN", "").strip()
    if token:
        brev.login(token)
    status = brev.instance_status(name)
    created = False
    if status is None:
        print(f"==> Creating Brev instance {name} {create_args}".rstrip())
        brev.run("create", name, *create_args.split(), timeout=1800)
        created = True
    elif status.upper() == "STOPPED":
        print(f"==> Starting Brev instance {name}")
        brev.run("start", name, timeout=1800)
    deadline = time.monotonic() + POLL_START_SECONDS
    while True:
        status = (brev.instance_status(name) or "").upper()
        if status == "RUNNING":
            print(f"    {name} is RUNNING")
            return created
        if status in ("FAILURE", "FAILED", "ERROR"):
            die(f"Brev instance {name} is {status}")
        if time.monotonic() > deadline:
            die(f"Brev instance {name} is not RUNNING after {POLL_START_SECONDS}s (status {status or 'unknown'})")
        time.sleep(15)


def prepare_vm(name: str) -> None:
    print(f"==> Preparing {name} (Docker, Compose)")
    proc = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", name, "bash", "-s"],
                          input=brev.PREP_SCRIPT, text=True, capture_output=True, timeout=1200, check=False)
    if proc.returncode != 0:
        die(f"VM preparation failed: {(proc.stderr or proc.stdout).strip()[-2000:]}")


# --------------------------------------------------------------------------- credentials
def _env_file_value(key: str) -> str:
    path = BACKEND_DIR / ".env"
    if not path.exists():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(key + "="):
            return line.split("=", 1)[1].strip().strip("'\"")
    return ""


def google_credentials_b64() -> str:
    value = os.environ.get("GOOGLE_SA_JSON_B64", "").strip() or _env_file_value("GOOGLE_SA_JSON_B64")
    if value:
        return value
    path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip() or _env_file_value("GOOGLE_APPLICATION_CREDENTIALS")
    if path and Path(path).is_file():
        return base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return ""


def _setting(key: str) -> str:
    return os.environ.get(key, "").strip() or _env_file_value(key)


# --------------------------------------------------------------------------- API
class Api:
    def __init__(self, base: str, email: str, password: str, workspace: Optional[str]) -> None:
        import httpx

        self.base = base.rstrip("/")
        self.http = httpx.Client(timeout=60)
        if email:
            r = self.http.post(f"{self.base}/auth/login", json={"email": email, "password": password})
            self.fail(r, "sign in")
            token = r.cookies.get(SESSION_COOKIE)
            if not token:
                die("Signed in, but no session cookie came back")
            # Sent explicitly: a Secure cookie would not travel over http://localhost.
            self.http.headers["Cookie"] = f"{SESSION_COOKIE}={token}"
            if r.json().get("must_change_password"):
                die("This account must change its password first (sign in once in the browser)")
            if workspace:
                self.fail(self.http.post(f"{self.base}/auth/workspace", json={"workspace_id": workspace}), "switch workspace")

    @staticmethod
    def fail(r: Any, what: str) -> None:
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail") or r.json().get("message") or r.text
            except ValueError:
                detail = r.text
            hint = " (sign in with --email)" if r.status_code == 401 else ""
            die(f"{what} failed: HTTP {r.status_code}: {str(detail)[:500]}{hint}")

    def get(self, path: str) -> Any:
        r = self.http.get(self.base + path)
        self.fail(r, f"GET {path}")
        return r.json()

    def send(self, method: str, path: str, body: Dict[str, Any], timeout: float = 60) -> Any:
        r = self.http.request(method, self.base + path, json=body, timeout=timeout)
        self.fail(r, f"{method} {path}")
        return r.json() if r.content else {}


def _server_named(api: Api, name: str) -> Optional[Dict[str, Any]]:
    for s in api.get("/remote-servers").get("servers") or []:
        if s.get("name") == name:
            return s
    return None


def register_server(api: Api, instance: str, ssh: Dict[str, Any], env_lines: List[str], forget_host_key: bool) -> int:
    name = f"brev-{instance}"
    config: Dict[str, Any] = {"host": ssh["host"], "port": ssh["port"], "username": ssh["username"],
                              "auth_method": "private_key", "deploy_path": "~/workflow-deployments"}
    if forget_host_key:
        config["host_fingerprint"] = ""  # a recreated instance has a new host key
    body = {"name": name, "provider": "ssh", "purpose": "workflow",
            "description": f"NVIDIA Brev instance {instance} (scripts/brev_deploy.py)", "config": config,
            "secrets": {"private_key": ssh["private_key"], "env_vars": "\n".join(env_lines)}}
    existing = _server_named(api, name)
    if existing:
        api.send("PUT", f"/remote-servers/{existing['id']}", body)
        print(f"==> Updated Remote Server {name} (#{existing['id']})")
        return int(existing["id"])
    created = api.send("POST", "/remote-servers", body)
    print(f"==> Registered Remote Server {name} (#{created['id']})")
    return int(created["id"])


def check_server(api: Api, server_id: int) -> None:
    result = api.send("POST", f"/remote-servers/{server_id}/check", {}, timeout=120)
    for c in result.get("checks") or []:
        if c.get("status") in ("fail", "warn"):
            print(f"  {'!' if c['status'] == 'fail' else '~'} {c.get('id')}: {c.get('message') or c.get('detail') or ''}")
    if not result.get("reachable"):
        die("The server is unreachable (see the failed checks above)")
    print(f"    check: {result.get('status')}")


def deploy(api: Api, server_id: int, workflow: str, action: str) -> None:
    dep = api.send("POST", f"/remote-servers/{server_id}/deploy-workflow", {"workflow_name": workflow, "action": action})
    dep_id = dep.get("id")
    print(f"==> Deployment #{dep_id} ({action})")
    shown = 0
    while True:
        cur = api.get(f"/remote-servers/deployments/{dep_id}")
        log = cur.get("log") or ""
        if len(log) > shown:
            print(log[shown:], end="" if log.endswith("\n") else "\n")
            shown = len(log)
        status = cur.get("status")
        if status in ("succeeded", "failed", "cancelled"):
            if status != "succeeded":
                die(f"Deployment #{dep_id} {status}: {cur.get('error') or ''}".strip())
            print(f"    deployment #{dep_id} succeeded")
            return
        time.sleep(3)


def remind_routing(deployment_name: str) -> None:
    print(f"""
Runs reach this worker only through its task queue. In the platform's settings
(deploy/.env on the VM, then deploy.sh; or backend/.env locally) set:
    DEPLOYMENT_NAME={deployment_name}
    WORKFLOW_WORKER_ENABLED=false     # so the backend's own worker does not take the runs
and keep TEMPORAL_NAMESPACE identical on both sides.""")


# --------------------------------------------------------------------------- commands
def _api(args: argparse.Namespace) -> Api:
    password = ""
    if args.email:
        password = os.environ.get("MDAT_PASSWORD") or getpass.getpass(f"Password for {args.email}: ")
    return Api(args.app_url, args.email, password, args.workspace)


def cmd_up(args: argparse.Namespace) -> None:
    sa = google_credentials_b64()
    if not sa:
        die("No service-account key for the worker: set GOOGLE_SA_JSON_B64 (base64 of the JSON key) or "
            "GOOGLE_APPLICATION_CREDENTIALS. The VM's own metadata credentials do not reach a Brev VM.")
    temporal_address = args.temporal_address or (f"{_setting('PUBLIC_HOST')}:7233" if _setting("PUBLIC_HOST") else "")
    if not temporal_address or temporal_address.startswith(("temporal:", "localhost:", "127.0.0.1:")):
        die("Give --temporal-address <public host>:7233: the worker connects back to the platform's Temporal")
    api = _api(args)
    created = ensure_running(args.instance, args.create_args)
    ssh = brev.ssh_details(args.instance)
    if ssh.get("proxied"):
        die("This instance is only reachable through Brev's SSH proxy. Add it in the app instead "
            "(Remote servers -> NVIDIA Brev) with a public IP override.")
    if not args.skip_prep:
        prepare_vm(args.instance)
    env_lines = [f"GOOGLE_SA_JSON_B64={sa}",
                 f"GOOGLE_CLOUD_PROJECT={_setting('GOOGLE_CLOUD_PROJECT')}",
                 f"TEMPORAL_ADDRESS={temporal_address}",
                 f"TEMPORAL_NAMESPACE={_setting('TEMPORAL_NAMESPACE') or 'mdat'}",
                 f"DEPLOYMENT_NAME={args.deployment_name}"]
    for key in ("CERT", "KEY", "CA"):
        value = _setting(f"WORKER_TEMPORAL_TLS_{key}")
        if value:
            env_lines.append(f"TEMPORAL_TLS_{key}={value}")
    if not _setting("WORKER_TEMPORAL_TLS_CERT"):
        print("    note: no WORKER_TEMPORAL_TLS_CERT; a platform with TEMPORAL_EXPOSE_TLS=true will refuse the worker")
    env_lines += list(args.env or [])
    server_id = register_server(api, args.instance, ssh, env_lines, forget_host_key=created)
    check_server(api, server_id)
    deploy(api, server_id, args.workflow, args.action)
    remind_routing(args.deployment_name)


def cmd_stop(args: argparse.Namespace) -> None:
    brev.run("stop", args.instance, timeout=600)
    print(f"Stopped {args.instance}")


def cmd_delete(args: argparse.Namespace) -> None:
    brev.run("delete", args.instance, timeout=600)
    print(f"Deleted Brev instance {args.instance}")
    if args.email:
        api = _api(args)
        server = _server_named(api, f"brev-{args.instance}")
        if server:
            r = api.http.delete(f"{api.base}/remote-servers/{server['id']}")
            api.fail(r, "delete the Remote Server")
            print(f"Removed Remote Server brev-{args.instance}")
    else:
        print(f"Remove the Remote Server brev-{args.instance} in the app (or pass --email).")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--instance", default="wf-worker")
    parser.add_argument("--app-url", default="http://localhost:8000/api")
    parser.add_argument("--email", default="", help="sign in as this user (password from MDAT_PASSWORD or a prompt)")
    parser.add_argument("--workspace", default="", help="workspace id to switch to after sign-in")
    sub = parser.add_subparsers(dest="command", required=True)
    up = sub.add_parser("up")
    up.add_argument("workflow")
    up.add_argument("--create-args", default="", help="passed to `brev create` verbatim (instance type etc.)")
    up.add_argument("--deployment-name", default="brev-worker", help="the worker's task queue (DEPLOYMENT_NAME)")
    up.add_argument("--action", default="bootstrap_compose", choices=["upload_only", "bootstrap", "bootstrap_compose"])
    up.add_argument("--temporal-address", default="", help="<public host>:7233 (default: PUBLIC_HOST:7233)")
    up.add_argument("--env", action="append", help="extra KEY=VALUE for the worker (repeatable)")
    up.add_argument("--skip-prep", action="store_true")
    sub.add_parser("stop")
    sub.add_parser("delete")
    args = parser.parse_args(argv)
    try:
        {"up": cmd_up, "stop": cmd_stop, "delete": cmd_delete}[args.command](args)
    except brev.BrevError as exc:
        die(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
