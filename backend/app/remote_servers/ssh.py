"""Thin, blocking paramiko SSH helpers.

Keys load in many formats (OpenSSH, PEM, PKCS#8, bare base64 DER); connections use
trust-on-first-use host-key pinning, or a Brev-signed certificate with one Brev
re-resolve retry; commands run with streaming output, a deadline, a cancel event and
optional stdin. Every failure is an ``SSHError`` with a human message; key material
is never echoed.

``AutoAddPolicy`` is safe only because the fingerprint is compared by hand after the
handshake. Brev's ingress has no stable host key, so Brev servers are authenticated
by certificate instead of a pin.
"""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import shlex
import socket
import time
from typing import Any, Callable, Dict, Optional, Tuple


class SSHError(RuntimeError):
    pass


def _paramiko():
    try:
        import paramiko  # noqa: WPS433 (lazy: optional dependency)
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise SSHError("SSH support needs the 'paramiko' package: pip install paramiko") from exc
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    return paramiko


# --------------------------------------------------------------------------- keys
def _parse_with_paramiko(text: str, passphrase: Optional[str]):
    paramiko = _paramiko()
    classes = [getattr(paramiko, n) for n in ("Ed25519Key", "ECDSAKey", "RSAKey", "DSSKey") if hasattr(paramiko, n)]
    for cls in classes:
        try:
            return cls.from_private_key(io.StringIO(text), password=passphrase or None)
        except paramiko.PasswordRequiredException as exc:
            raise SSHError("The private key is encrypted — enter its passphrase") from exc
        except (paramiko.SSHException, ValueError, TypeError, IndexError):
            continue
    return None


def _to_openssh(text: str, passphrase: Optional[str]) -> Optional[str]:
    try:
        from cryptography.hazmat.primitives import serialization
    except ImportError:  # pragma: no cover
        return None
    password = passphrase.encode() if passphrase else None
    candidates = []
    if "-----" in text:
        data = text.encode()
        candidates.append(lambda: serialization.load_pem_private_key(data, password=password))
        candidates.append(lambda: serialization.load_ssh_private_key(data, password=password))
    else:
        try:
            der = base64.b64decode("".join(text.split()), validate=False)
        except (ValueError, TypeError):
            der = b""
        if der:
            candidates.append(lambda: serialization.load_der_private_key(der, password=password))
    for load in candidates:
        try:
            key = load()
        except TypeError as exc:
            if "encrypted" in str(exc).lower() or "password" in str(exc).lower():
                raise SSHError("The private key is encrypted — enter its passphrase") from exc
            continue
        except (ValueError, Exception):  # noqa: BLE001 - any parse failure means "not this format"
            continue
        try:
            return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                     serialization.NoEncryption()).decode()
        except Exception:  # noqa: BLE001
            continue
    return None


def _load_key(text: Optional[str], passphrase: Optional[str] = None):
    if not text or not str(text).strip():
        raise SSHError("No private key is stored for this server — re-provision it (Brev) or paste the key under Edit")
    text = str(text).replace("\r\n", "\n").replace("\r", "\n").strip() + "\n"
    key = _parse_with_paramiko(text, passphrase)
    if key is not None:
        return key
    converted = _to_openssh(text, passphrase)
    if converted:
        key = _parse_with_paramiko(converted, None)
        if key is not None:
            return key
    first = text.strip().splitlines()[0] if text.strip() else ""
    if first.startswith("-----"):
        where = f"its first line is '{first[:60]}'"
    else:
        where = "it has no -----BEGIN … PRIVATE KEY----- line"
    raise SSHError(f"Could not parse the private key ({where}) — paste the whole key file, including the BEGIN and END lines")


def fingerprint(key: Any) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


# --------------------------------------------------------------------------- connect
def connect(config: Dict[str, Any], secrets: Dict[str, Any], timeout: int = 12,
            expected_fingerprint: Optional[str] = None):
    try:
        return _connect(config, secrets, timeout, expected_fingerprint)
    except SSHError as original:
        if not (config.get("brev_env") and config.get("instance_name")):
            raise
        from app.remote_servers import brev, store

        try:
            fresh = brev.resolve_connection(config["instance_name"], config.get("public_host") or None,
                                            config.get("public_port") or None)
        except brev.BrevError:
            raise original
        changed = {k: v for k, v in fresh.items() if v is not None and config.get(k) != v}
        if not changed:
            raise original
        config = {**config, **changed}
        config.pop("host_fingerprint", None)
        client = _connect(config, secrets, timeout, None)
        try:
            store.update_brev_connection(config["instance_name"], fresh)
        except Exception:  # noqa: BLE001 - saving is best effort; the connection works
            logging.getLogger(__name__).warning("Could not save the refreshed Brev connection", exc_info=True)
        return client


def _connect(config: Dict[str, Any], secrets: Dict[str, Any], timeout: int,
             expected_fingerprint: Optional[str]):
    paramiko = _paramiko()
    host = str(config.get("host") or "").strip()
    port = int(config.get("port") or 22)
    username = str(config.get("username") or "").strip()
    is_brev = bool(config.get("brev_env"))

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs: Dict[str, Any] = dict(hostname=host, port=port, username=username, timeout=timeout,
                                  banner_timeout=timeout, auth_timeout=timeout,
                                  allow_agent=False, look_for_keys=False)
    if is_brev:
        from app.remote_servers import brev

        try:
            minted = brev.mint_cert(config["brev_env"], config.get("brev_port_id") or "",
                                    config.get("brev_linux_user") or username)
        except brev.BrevError as exc:
            raise SSHError(str(exc)) from exc
        pkey = _load_key(minted["private_key"])
        try:
            pkey.load_certificate(minted["certificate"])
        except Exception as exc:  # noqa: BLE001
            raise SSHError(f"Could not use the Brev certificate: {exc}") from exc
        kwargs["pkey"] = pkey
    elif (config.get("auth_method") or "private_key") == "password":
        kwargs["password"] = secrets.get("password") or ""
    else:
        kwargs["pkey"] = _load_key(secrets.get("private_key"), secrets.get("passphrase"))

    try:
        client.connect(**kwargs)
    except paramiko.AuthenticationException as exc:
        client.close()
        raise SSHError(f"Authentication failed for user '{username}'") from exc
    except (socket.timeout, TimeoutError) as exc:
        client.close()
        raise SSHError("Timed out connecting over SSH") from exc
    except paramiko.SSHException as exc:
        client.close()
        if "banner" in str(exc).lower():
            raise SSHError(f"Port {port} on {host} accepted the connection but no SSH server answered — "
                           "check the port, or whether a proxy or another service is listening there") from exc
        raise SSHError(f"SSH negotiation failed: {exc}") from exc
    except OSError as exc:
        client.close()
        raise SSHError(f"Cannot connect: {exc}") from exc

    transport = client.get_transport()
    got = fingerprint(transport.get_remote_server_key()) if transport else ""
    if expected_fingerprint and not is_brev and got and got != expected_fingerprint:
        client.close()
        raise SSHError(f"Host key changed (expected {expected_fingerprint}, got {got}). "
                       "If the server was rebuilt, clear the stored fingerprint in its settings.")
    client.host_fingerprint = got
    return client


# --------------------------------------------------------------------------- run
def run(client: Any, command: str, timeout: int = 60, on_output: Optional[Callable[[str], None]] = None,
        cancel: Any = None, stdin: Optional[str] = None) -> Tuple[int, str]:
    transport = client.get_transport()
    if transport is None:
        raise SSHError("The SSH connection is closed")
    channel = transport.open_session()
    channel.set_combine_stderr(True)
    channel.exec_command(command)
    if stdin is not None:
        channel.sendall(stdin.encode())
    channel.shutdown_write()
    chunks = []
    deadline = time.monotonic() + timeout
    try:
        while True:
            if cancel is not None and cancel.is_set():
                channel.close()
                raise SSHError("Stopped")
            got_data = False
            while channel.recv_ready():
                data = channel.recv(65536)
                if not data:
                    break
                got_data = True
                text = data.decode("utf-8", errors="replace")
                chunks.append(text)
                if on_output:
                    on_output(text)
            if channel.exit_status_ready() and not channel.recv_ready():
                break
            if time.monotonic() > deadline:
                channel.close()
                raise SSHError(f"Command timed out after {timeout}s")
            if not got_data:
                time.sleep(0.1)
        code = channel.recv_exit_status()
    finally:
        try:
            channel.close()
        except Exception:  # noqa: BLE001
            pass
    return code, "".join(chunks)


def shell_path(path: str) -> str:
    if path == "~":
        return '"$HOME"'
    if path.startswith("~/"):
        return '"$HOME"/' + shlex.quote(path[2:])
    return shlex.quote(path)
