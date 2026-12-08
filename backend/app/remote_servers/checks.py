"""Step-by-step diagnostics of whether a remote server is usable.

DNS, TCP (with probing for the likely cause) and TLS expiry; for HTTP servers the
health and deploy endpoints; for SSH servers login, host key and host facts (python,
venv, Docker, compose, deploy directory, disk, memory). The overall status is
healthy, degraded or unreachable. ``run_checks`` never raises.

Side effect: the SSH facts script creates the deploy directory (``mkdir -p``). The
first successful SSH check returns the host fingerprint in the facts; the route
stores it.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
import ssl
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx

from app.remote_servers import providers
from app.remote_servers.edge import EDGE_BLOCK_ADVICE, edge_block

_CONNECTIVITY = {"dns", "tcp", "ssh_auth"}
_TCP_TIMEOUT = 8.0
_HTTP_TIMEOUT = 8.0


def _progress_report(label: str) -> None:
    try:
        from app import progress
    except ImportError:  # the progress package is optional for this module
        return
    try:
        progress.note(label)
    except Exception:  # noqa: BLE001 - progress must never break a check
        pass


class _Report:
    def __init__(self) -> None:
        self.checks: List[Dict[str, Any]] = []
        self.system: Dict[str, Any] = {}
        self.facts: Dict[str, Any] = {}

    def add(self, id: str, label: str, status: str, detail: str = "", **extra: Any) -> Dict[str, Any]:
        entry = {"id": id, "label": label, "status": status, "detail": detail, **extra}
        self.checks.append(entry)
        _progress_report(f"Checked {label}: {status}")
        return entry

    def failed(self) -> bool:
        return any(c["status"] == "fail" for c in self.checks)

    def result(self, started: float) -> Dict[str, Any]:
        statuses = [c["status"] for c in self.checks]
        connectivity_failed = any(c["status"] == "fail" and c["id"] in _CONNECTIVITY for c in self.checks)
        if connectivity_failed:
            status = "unreachable"
        elif "fail" in statuses or "warn" in statuses:
            status = "degraded"
        else:
            status = "healthy"
        return {
            "status": status,
            "ok": status == "healthy",
            "reachable": not connectivity_failed,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "duration_ms": int((time.monotonic() - started) * 1000),
            "checks": self.checks,
            "system": self.system,
            **self.facts,
        }


# --------------------------------------------------------------------------- helpers
def http_auth(config: Dict[str, Any], secrets: Dict[str, Any]) -> Tuple[Dict[str, str], Optional[Tuple[str, str]]]:
    mode = (config.get("auth_type") or "none").lower()
    headers: Dict[str, str] = {}
    basic: Optional[Tuple[str, str]] = None
    token = secrets.get("auth_token")
    if mode == "bearer" and token:
        headers["Authorization"] = f"Bearer {token}"
    elif mode == "header" and token:
        headers[str(config.get("auth_header") or "X-API-Key")] = str(token)
    elif mode == "basic":
        basic = (str(config.get("basic_username") or ""), str(secrets.get("basic_password") or ""))
    return headers, basic


def _verify_tls(config: Dict[str, Any]) -> bool:
    return str(config.get("verify_tls", "true")).strip().lower() != "false"


async def _dns(report: _Report, host: str) -> bool:
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except socket.gaierror as exc:
        report.add("dns", "DNS", "fail", f"Cannot resolve {host}: {exc.strerror or exc}")
        return False
    except Exception as exc:  # noqa: BLE001
        report.add("dns", "DNS", "fail", f"Cannot resolve {host}: {exc}")
        return False
    addresses = sorted({i[4][0] for i in infos})[:4]
    report.add("dns", "DNS", "pass", f"{host} → {', '.join(addresses)}", addresses=addresses)
    return True


async def _port_open(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except Exception:  # noqa: BLE001
        return False
    writer.close()
    try:
        await writer.wait_closed()
    except Exception:  # noqa: BLE001
        pass
    return True


def _private_address(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            ip = ipaddress.ip_address(socket.gethostbyname(host))
        except (OSError, ValueError):
            return False
    if ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"):
        return True
    return ip.is_private or ip.is_reserved or ip.is_loopback or ip.is_link_local


async def _explain_unreachable(host: str, port: int, timed_out: bool) -> str:
    if _private_address(host):
        return (f"{host} is a private address — it is reachable only from the same network (VPC, LAN or VPN). "
                "Use the server's public address, or run this backend inside that network.")
    if not timed_out:
        return (f"{host} refused the connection on port {port}: nothing is listening there. "
                "Check that the service is running (for SSH: `systemctl status ssh`) and the port is right.")
    for probe in (443, 80):
        if probe != port and await _port_open(host, probe):
            return (f"{host} answers on port {probe} but port {port} timed out, so the port is filtered. "
                    f"Allow inbound TCP {port} from this backend in the security group, NSG, firewall rule or `ufw`.")
    return (f"Connecting to {host}:{port} timed out: packets are being dropped. The host may be down, or a firewall, "
            "security group or NSG blocks the port.")


async def _tcp(report: _Report, host: str, port: int) -> bool:
    started = time.monotonic()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), _TCP_TIMEOUT)
    except (asyncio.TimeoutError, TimeoutError):
        report.add("tcp", f"TCP {port}", "fail", await _explain_unreachable(host, port, True))
        return False
    except ConnectionRefusedError:
        report.add("tcp", f"TCP {port}", "fail", await _explain_unreachable(host, port, False))
        return False
    except OSError as exc:
        timed_out = getattr(exc, "winerror", None) == 10060 or "timed out" in str(exc).lower()
        refused = getattr(exc, "winerror", None) == 10061 or "refused" in str(exc).lower()
        if timed_out or refused:
            report.add("tcp", f"TCP {port}", "fail", await _explain_unreachable(host, port, timed_out))
        else:
            report.add("tcp", f"TCP {port}", "fail", f"Cannot connect to {host}:{port}: {exc}")
        return False
    latency = int((time.monotonic() - started) * 1000)
    writer.close()
    try:
        await writer.wait_closed()
    except Exception:  # noqa: BLE001
        pass
    report.add("tcp", f"TCP {port}", "pass", f"Connected to {host}:{port} in {latency} ms", latency_ms=latency)
    return True


def _cert_days_left(host: str, port: int, verify: bool) -> Tuple[Optional[int], Optional[str]]:
    """Returns (days left, untrusted reason)."""
    untrusted: Optional[str] = None
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=_TCP_TIMEOUT) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as tls:
                cert = tls.getpeercert()
    except ssl.SSLCertVerificationError as exc:
        untrusted = exc.verify_message or str(exc)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((host, port), timeout=_TCP_TIMEOUT) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as tls:
                der = tls.getpeercert(binary_form=True)
        cert = _decode_der(der)
    not_after = (cert or {}).get("notAfter")
    if not not_after:
        return None, untrusted
    expires = datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), tz=timezone.utc)
    return (expires - datetime.now(timezone.utc)).days, untrusted


def _decode_der(der: Optional[bytes]) -> Dict[str, Any]:
    if not der:
        return {}
    try:
        from cryptography import x509

        cert = x509.load_der_x509_certificate(der)
        expiry = getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after.replace(tzinfo=timezone.utc)
        return {"notAfter": expiry.strftime("%b %d %H:%M:%S %Y GMT")}
    except Exception:  # noqa: BLE001
        return {}


async def _tls(report: _Report, host: str, port: int, verify: bool) -> None:
    try:
        days, untrusted = await asyncio.to_thread(_cert_days_left, host, port, verify)
    except Exception as exc:  # noqa: BLE001
        report.add("tls", "TLS", "fail", f"TLS handshake failed: {exc}")
        return
    if untrusted:
        if verify:
            report.add("tls", "TLS", "fail", f"Certificate is not trusted: {untrusted}")
            return
        report.add("tls_trust", "TLS trust", "warn",
                   f"Certificate is not trusted ({untrusted}); verification is disabled for this server")
    if days is None:
        report.add("tls", "TLS", "warn", "Could not read the certificate expiry")
    elif days < 0:
        report.add("tls", "TLS", "fail", f"Certificate expired {-days} days ago", days_left=days)
    elif days < 14:
        report.add("tls", "TLS", "warn", f"Certificate expires in {days} days", days_left=days)
    else:
        report.add("tls", "TLS", "pass", f"Certificate valid for {days} more days", days_left=days)


# --------------------------------------------------------------------------- HTTP
async def _check_http(report: _Report, config: Dict[str, Any], secrets: Dict[str, Any]) -> None:
    url = str(config.get("url") or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        report.add("config", "Configuration", "fail", "The URL must be an absolute http:// or https:// address")
        return
    report.add("config", "Configuration", "pass", url)
    host = parts.hostname
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if not await _dns(report, host):
        return
    if not await _tcp(report, host, port):
        return
    verify = _verify_tls(config)
    if parts.scheme == "https":
        await _tls(report, host, port, verify)
    else:
        report.add("tls", "TLS", "warn", "Plain HTTP — credentials and code travel unencrypted")

    headers, basic = http_auth(config, secrets)
    origin = f"{parts.scheme}://{parts.netloc}"
    health_path = str(config.get("health_path") or "/health")
    if not health_path.startswith("/"):
        health_path = "/" + health_path
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT, verify=verify, follow_redirects=True,
                                 headers=headers, auth=basic) as client:
        try:
            resp = await client.get(origin + health_path)
        except httpx.HTTPError as exc:
            report.add("health", "Health endpoint", "warn", f"GET {health_path} failed: {exc}")
        else:
            blocked = edge_block(resp)
            if resp.status_code < 300:
                try:
                    report.facts["health"] = resp.json()
                except ValueError:
                    pass
                report.add("health", "Health endpoint", "pass", f"GET {health_path} → HTTP {resp.status_code}")
            elif blocked:
                report.add("health", "Health endpoint", "fail", f"{blocked}. {EDGE_BLOCK_ADVICE}")
            elif resp.status_code in (401, 403):
                report.add("health", "Health endpoint", "fail",
                           f"GET {health_path} → HTTP {resp.status_code}: credentials rejected")
            else:
                report.add("health", "Health endpoint", "warn", f"GET {health_path} → HTTP {resp.status_code}")

        try:
            resp = await client.get(url)
        except httpx.HTTPError as exc:
            report.add("endpoint", "Deploy endpoint", "fail", f"GET {url} failed: {exc}")
            return
        blocked = edge_block(resp)
        if resp.status_code == 404:
            report.add("endpoint", "Deploy endpoint", "fail", "HTTP 404 — check the URL path")
        elif blocked:
            report.add("endpoint", "Deploy endpoint", "fail", f"{blocked}. {EDGE_BLOCK_ADVICE}")
        elif resp.status_code in (401, 403):
            report.add("endpoint", "Deploy endpoint", "fail", f"HTTP {resp.status_code}: credentials rejected")
        else:
            report.add("endpoint", "Deploy endpoint", "pass", f"Route exists (GET → HTTP {resp.status_code})")


# --------------------------------------------------------------------------- SSH
_FACTS_SCRIPT = r"""DEPLOY_PATH=__DEPLOY_PATH__
mkdir -p "$DEPLOY_PATH" 2>/dev/null
echo "os=$( . /etc/os-release 2>/dev/null && echo "$PRETTY_NAME" || uname -s)"
echo "kernel=$(uname -r)"
echo "arch=$(uname -m)"
echo "cpus=$(nproc 2>/dev/null || echo '')"
echo "mem_total_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo 2>/dev/null)"
echo "mem_avail_mb=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo 2>/dev/null)"
echo "load=$(cut -d' ' -f1-3 /proc/loadavg 2>/dev/null)"
echo "uptime=$(uptime -p 2>/dev/null || uptime)"
echo "python=$(python3 --version 2>/dev/null | awk '{print $2}')"
if python3 -c 'import venv, ensurepip' >/dev/null 2>&1; then echo "python_venv=yes"; else echo "python_venv=no"; fi
echo "docker=$(docker --version 2>/dev/null | sed 's/^Docker version //; s/,.*//')"
if docker compose version >/dev/null 2>&1; then echo "compose=$(docker compose version --short 2>/dev/null)"; elif command -v docker-compose >/dev/null 2>&1; then echo "compose=$(docker-compose version --short 2>/dev/null)"; else echo "compose="; fi
if docker info >/dev/null 2>&1; then echo "docker_access=yes"; else echo "docker_access=no"; fi
if [ -w "$DEPLOY_PATH" ]; then echo "deploy_writable=yes"; else echo "deploy_writable=no"; fi
echo "deploy_path=$(cd "$DEPLOY_PATH" 2>/dev/null && pwd)"
echo "disk_free_mb=$(df -Pm "$DEPLOY_PATH" 2>/dev/null | awk 'NR==2 {print $4}')"
"""


def _parse_facts(output: str) -> Dict[str, str]:
    facts: Dict[str, str] = {}
    for line in output.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() and " " not in key.strip():
            facts[key.strip()] = value.strip()
    return facts


def _int(value: Any) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _evaluate_host(report: _Report, facts: Dict[str, str]) -> None:
    if facts.get("python"):
        report.add("python", "Python", "pass", f"Python {facts['python']}")
    else:
        report.add("python", "Python", "fail", "python3 is not installed — install it (apt install python3)")
    if facts.get("python_venv") != "yes":
        report.add("venv", "Python venv", "warn", "The venv module is missing — install python3-venv")
    else:
        report.add("venv", "Python venv", "pass", "venv available")
    if not facts.get("docker"):
        report.add("docker", "Docker", "warn", "Docker is not installed (needed only for Docker Compose deploys)")
    else:
        report.add("docker", "Docker", "pass", f"Docker {facts['docker']}")
        if facts.get("docker_access") != "yes":
            report.add("docker_access", "Docker access", "warn",
                       "This user cannot talk to the Docker daemon — add it to the docker group "
                       "(sudo usermod -aG docker $USER) and log in again")
        if not facts.get("compose"):
            report.add("compose", "Docker Compose", "warn", "Docker Compose is not installed")
        else:
            report.add("compose", "Docker Compose", "pass", f"Compose {facts['compose']}")
    path = facts.get("deploy_path") or ""
    if facts.get("deploy_writable") == "yes":
        report.add("deploy_dir", "Deploy directory", "pass", f"{path} is writable")
    else:
        report.add("deploy_dir", "Deploy directory", "fail", f"The deploy directory {path} is not writable" if path else "The deploy directory could not be created or is not writable")
    disk = _int(facts.get("disk_free_mb"))
    if disk is None:
        report.add("disk", "Disk", "warn", "Could not read free disk space")
    elif disk < 500:
        report.add("disk", "Disk", "fail", f"Only {disk} MB free", free_mb=disk)
    elif disk < 2048:
        report.add("disk", "Disk", "warn", f"{disk} MB free — low", free_mb=disk)
    else:
        report.add("disk", "Disk", "pass", f"{disk} MB free", free_mb=disk)
    mem = _int(facts.get("mem_total_mb"))
    if mem is not None and mem < 1024:
        report.add("memory", "Memory", "warn", f"Only {mem} MB of memory", total_mb=mem)
    elif mem is not None:
        report.add("memory", "Memory", "pass", f"{mem} MB total, {facts.get('mem_avail_mb') or '?'} MB available",
                   total_mb=mem)


async def _check_ssh(report: _Report, config: Dict[str, Any], secrets: Dict[str, Any]) -> None:
    from app.remote_servers import ssh

    host = str(config.get("host") or "").strip()
    username = str(config.get("username") or "").strip()
    port = int(config.get("port") or 22)
    if not host or not username:
        report.add("config", "Configuration", "fail", "Host and username are required")
        return
    report.add("config", "Configuration", "pass", f"{username}@{host}:{port}")
    if not await _dns(report, host):
        return
    if not await _tcp(report, host, port):
        return
    expected = config.get("host_fingerprint") or None
    try:
        client = await asyncio.to_thread(ssh.connect, config, secrets, 12, expected)
    except ssh.SSHError as exc:
        report.add("ssh_auth", "SSH login", "fail", str(exc))
        return
    try:
        report.add("ssh_auth", "SSH login", "pass", f"Logged in as {username}")
        got = getattr(client, "host_fingerprint", "") or ""
        if config.get("brev_env"):
            report.add("host_key", "Host key", "pass", "Brev certificate authentication (no host-key pin)")
        elif expected:
            report.add("host_key", "Host key", "pass", f"matches stored key {got}")
        else:
            report.add("host_key", "Host key", "pass", f"{got} recorded on first use")
        if got:
            report.facts["host_fingerprint"] = got
        deploy_path = str(config.get("deploy_path") or "~/workflow-deployments")
        script = _FACTS_SCRIPT.replace("__DEPLOY_PATH__", ssh.shell_path(deploy_path))
        try:
            code, output = await asyncio.to_thread(ssh.run, client, script, 30)
        except ssh.SSHError as exc:
            report.add("facts", "Host facts", "fail", f"Could not read host facts: {exc}")
            return
        facts = _parse_facts(output)
        report.system.update(facts)
        _evaluate_host(report, facts)
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- entry
async def run_checks(provider_id: str, config: Dict[str, Any], secrets: Dict[str, Any]) -> Dict[str, Any]:
    started = time.monotonic()
    report = _Report()
    try:
        p = providers.get_provider(provider_id) or {}
        if p.get("transport") == "ssh":
            await _check_ssh(report, dict(config or {}), dict(secrets or {}))
        else:
            await _check_http(report, dict(config or {}), dict(secrets or {}))
    except Exception as exc:  # noqa: BLE001 - a check never returns a 500
        report.add("internal", "Internal error", "fail", f"{type(exc).__name__}: {exc}")
    return report.result(started)
