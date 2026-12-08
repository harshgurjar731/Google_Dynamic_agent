"""Blocking NVIDIA Brev CLI helpers: resolve an instance's SSH host, port, user, key
and certificate parameters, mint short-lived SSH certificates, list instances and
orgs, log in and out. On Windows every call goes through WSL.

No app imports: ``scripts/brev_deploy.py`` uses this module standalone.

Brev instances accept only short-lived certificates (about five minutes), so one is
minted per connection. Brev's SSH config may point at a private 100.64/10 address or
go through a cloudflared proxy, which paramiko cannot use, so a public host/port
override is needed. Error messages show only ``args[:3]`` so a login token never
appears in them (it is still visible on the host's process list while it runs).
"""
from __future__ import annotations

import functools
import os
import re
import shlex
import subprocess
from typing import Any, Dict, List, Optional

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

PREP_SCRIPT = r"""set -e
need_apt=""
command -v python3 >/dev/null 2>&1 || need_apt="$need_apt python3"
python3 -c 'import venv' >/dev/null 2>&1 || need_apt="$need_apt python3-venv"
command -v unzip >/dev/null 2>&1 || need_apt="$need_apt unzip"
if [ -n "$need_apt" ]; then
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $need_apt
fi
if ! docker compose version >/dev/null 2>&1 && ! command -v docker-compose >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
fi
if ! id -nG "$USER" | grep -qw docker; then
  sudo usermod -aG docker "$USER" || true
fi
echo "prep ok"
"""


class BrevError(RuntimeError):
    pass


class BrevNotInstalled(BrevError):
    pass


class BrevLoginRequired(BrevError):
    pass


_LOGGED_OUT = re.compile(r"currently logged out|not logged in|please log in", re.I)
LOGIN_ADVICE = ("The Brev CLI on the backend host is not logged in. Log in under Remote servers → Accounts → NVIDIA Brev "
                "(paste a token from brev.nvidia.com), or run `brev login` on the backend host.")


def cli_prefix() -> List[str]:
    if os.name == "nt" and os.environ.get("BREV_NATIVE") != "1":
        prefix = ["wsl"]
        distro = os.environ.get("BREV_WSL_DISTRO")
        if distro:
            prefix += ["-d", distro]
        return prefix + ["-e"]
    return []


@functools.lru_cache(maxsize=1)
def _brev_binary() -> str:
    override = os.environ.get("BREV_CLI")
    if override:
        return override
    try:
        out = subprocess.run(cli_prefix() + ["sh", "-c", 'command -v brev || { [ -x "$HOME/.local/bin/brev" ] && echo "$HOME/.local/bin/brev"; }'],
                             capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
        path = (out.stdout or "").strip().splitlines()
        if path and path[-1].strip():
            return path[-1].strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "brev"


def _exec(argv: List[str], input: Optional[str] = None, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(cli_prefix() + argv, input=input, capture_output=True, text=True, timeout=timeout,
                          stdin=None if input is not None else subprocess.DEVNULL)


def run(*args: str, input: Optional[str] = None, check: bool = True, timeout: int = 900, login_check: bool = True) -> str:
    argv = [_brev_binary(), *args]
    label = " ".join(["brev", *args[:3]])
    try:
        proc = _exec(argv, input=input, timeout=timeout)
    except FileNotFoundError as exc:
        raise BrevNotInstalled("The Brev CLI is not installed on the backend host (or WSL is missing).") from exc
    except subprocess.TimeoutExpired as exc:
        raise BrevError(f"`{label}` timed out after {timeout}s") from exc
    out = ANSI.sub("", (proc.stdout or "") + (proc.stderr or ""))
    if proc.returncode == 127 or "execvpe" in out:
        raise BrevNotInstalled("The Brev CLI is not installed on the backend host (or not on its PATH).")
    if login_check and _LOGGED_OUT.search(out):
        raise BrevLoginRequired(LOGIN_ADVICE)
    if check and proc.returncode != 0:
        raise BrevError(f"`{label}` failed (exit {proc.returncode}):\n{out.strip()}")
    return out


def _shell(script: str, timeout: int = 60) -> subprocess.CompletedProcess:
    try:
        return _exec(["sh", "-c", script], timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise BrevError(f"`sh -c …` timed out after {timeout}s") from exc


# --------------------------------------------------------------------------- account
def clean_token(token: str) -> str:
    t = (token or "").strip()
    m = re.search(r"--token[ =]+(\S+)", t)
    if m:
        t = m.group(1)
    return t.strip().strip("'\"")


def login(token: str) -> str:
    return run("login", "--token", clean_token(token), timeout=120, login_check=False)


def logout() -> str:
    return run("logout", check=False, login_check=False)


def set_org(org: str) -> str:
    return run("set", org, timeout=120)


def orgs() -> List[Dict[str, Any]]:
    out = run("org", "ls")
    result: List[Dict[str, Any]] = []
    for line in out.splitlines():
        line = line.rstrip()
        if not line.strip() or line.strip().upper().startswith(("NAME", "YOU HAVE", "ORG")):
            continue
        active = line.lstrip().startswith("*")
        parts = line.replace("*", " ").split()
        if not parts:
            continue
        result.append({"name": parts[0], "id": parts[1] if len(parts) > 1 else parts[0], "active": active})
    return result


def list_instances() -> List[Dict[str, Any]]:
    out = run("ls")
    lines = out.splitlines()
    header_idx = next((i for i, l in enumerate(lines) if "NAME" in l.upper() and "STATUS" in l.upper()), None)
    if header_idx is None:
        return []
    header = lines[header_idx]
    status_col = header.upper().index("STATUS")
    cols = [m.start() for m in re.finditer(r"\S+", header)]
    names = [header[c:].split()[0].upper() for c in cols]
    result = []
    for line in lines[header_idx + 1:]:
        if not line.strip():
            break
        row: Dict[str, Any] = {}
        for i, c in enumerate(cols):
            end = cols[i + 1] if i + 1 < len(cols) else len(line)
            row[names[i].lower()] = line[c:end].strip() if c < len(line) else ""
        row.setdefault("name", line.split()[0])
        row["status"] = (line[status_col:].split() or [""])[0]
        result.append(row)
    return result


def instance_status(name: str) -> Optional[str]:
    for inst in list_instances():
        if inst.get("name") == name:
            return (inst.get("status") or "").upper()
    return None


def require_running(name: str) -> None:
    status = instance_status(name)
    if status is None:
        raise BrevError(f"No Brev instance named '{name}' in `brev ls` — check the name and the active organization.")
    if status != "RUNNING":
        raise BrevError(f"Brev instance '{name}' is {status} — start it in the Brev console first")


# --------------------------------------------------------------------------- ssh
def _fix_ssh_permissions() -> None:
    proc = _shell('chmod 700 "$HOME/.ssh" 2>&1; for f in "$HOME/.ssh/config" "$HOME/.brev/ssh_config"; do [ -e "$f" ] && chmod go-w "$f" 2>&1; done; true')
    out = (proc.stdout or "") + (proc.stderr or "")
    if "Operation not permitted" in out:
        raise BrevError("The SSH config files are owned by another user. If the backend runs in Docker, fix them with: "
                        "docker compose exec -u root backend chown -R $(id -u):$(id -g) /root/.ssh /root/.brev")


def cert_params(name: str) -> Optional[Dict[str, str]]:
    proc = _shell('cat "$HOME/.brev/ssh_config" 2>/dev/null || true')
    text = proc.stdout or ""
    pattern = re.compile(r'Match\s+host\s+' + re.escape(name) + r'\s+exec\s+"[^"]*brev\s+mint-cert\s+([^"]*)"', re.I)
    m = pattern.search(text)
    if not m:
        return None
    args = shlex.split(m.group(1))

    def opt(flag: str) -> str:
        return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else ""

    return {"brev_env": opt("--env"), "brev_port_id": opt("--port"), "brev_linux_user": opt("--linux-user")}


def mint_cert(env: str, port_id: str, linux_user: str) -> Dict[str, str]:
    out_key = f"~/.brev/ssh-certs/app-{env}"
    run("mint-cert", "--env", env, "--port", port_id, "--linux-user", linux_user, "--out-key", out_key, timeout=120)
    key = _shell(f'cat {out_key.replace("~", "$HOME", 1)}').stdout or ""
    cert = _shell(f'cat {out_key.replace("~", "$HOME", 1)}-cert.pub').stdout or ""
    if "PRIVATE KEY" not in key or "cert" not in cert:
        raise BrevError("brev mint-cert did not produce a key and certificate")
    return {"private_key": key, "certificate": cert.strip()}


def ssh_details(name: str) -> Dict[str, Any]:
    run("refresh", timeout=300)
    _fix_ssh_permissions()
    proc = _shell(f"ssh -G {shlex.quote(name)}")
    if proc.returncode != 0:
        raise BrevError(f"`ssh -G {name}` failed: {(proc.stderr or proc.stdout).strip()}")
    cfg: Dict[str, List[str]] = {}
    for line in (proc.stdout or "").splitlines():
        k, _, v = line.partition(" ")
        cfg.setdefault(k.lower(), []).append(v.strip())
    details: Dict[str, Any] = {
        "host": (cfg.get("hostname") or [name])[0],
        "port": int((cfg.get("port") or ["22"])[0]),
        "username": (cfg.get("user") or ["ubuntu"])[0] or "ubuntu",
        "proxied": any(v and v != "none" for v in (cfg.get("proxycommand") or []) + (cfg.get("proxyjump") or [])),
    }
    identities = sorted(cfg.get("identityfile") or [], key=lambda p: 0 if "brev" in p else 1)
    for path in identities:
        text = _shell(f'cat {path.replace("~", "$HOME", 1)} 2>/dev/null || true').stdout or ""
        if "PRIVATE KEY" in text:
            details["private_key"] = text
            break
    params = cert_params(name)
    if params:
        details.update(params)
    if "private_key" not in details:
        if params and params.get("brev_env"):
            details["private_key"] = mint_cert(params["brev_env"], params["brev_port_id"], params["brev_linux_user"])["private_key"]
        else:
            raise BrevError(f"No SSH key found for Brev instance '{name}'")
    return details


def override_port(details: Dict[str, Any], public_host: Optional[str], public_port: Optional[int]) -> int:
    if public_port:
        return int(public_port)
    if public_host and public_host == details.get("host"):
        return int(details.get("port") or 22)
    return 22


def resolve_connection(name: str, public_host: Optional[str] = None, public_port: Optional[int] = None) -> Dict[str, Any]:
    require_running(name)
    details = ssh_details(name)
    if public_host or public_port:
        host = public_host or details["host"]
        port = override_port(details, public_host, public_port)
    else:
        if details.get("proxied"):
            raise BrevError(f"Brev reaches '{name}' through a proxy, which this backend cannot use — set its public host (and port) under Edit.")
        host, port = details["host"], details["port"]
    return {"host": host, "port": port, "username": details.get("username") or "ubuntu",
            "brev_env": details.get("brev_env"), "brev_port_id": details.get("brev_port_id"), "brev_linux_user": details.get("brev_linux_user")}
