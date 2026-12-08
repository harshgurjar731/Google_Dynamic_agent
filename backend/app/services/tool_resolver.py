"""HTTP client for the Docker Tool Service (singleton ``tool_resolver``).

Listing, versions, approval and deletion; execution with vault-supplied secrets;
synthesis jobs with progress streaming; and the Tool Service's MCP registry. Requests
that provably never reached the service are retried while it restarts; an execution is
never sent twice.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional

import httpx

from app.config import settings
from app.core.specs import CodeNeed, CodeResolution

logger = logging.getLogger(__name__)

_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout)
_PROXY_DOWN = (502, 503, 504)

OnEvent = Optional[Callable[[Dict[str, Any]], Any]]


class ToolServiceUnavailable(Exception):
    """The Tool Service could not be reached within the wait."""


def _base_name(name: str) -> str:
    """Vault access is granted to a tool, not to one version of it."""
    return (name or "").split("@", 1)[0]


def resolution_to_result(resolution: CodeResolution) -> Dict[str, Any]:
    if resolution.status in ("built", "reused"):
        status = "approved"
    elif resolution.status == "pending_approval":
        status = "pending_approval"
    else:
        status = "failed"
    out = resolution.as_dict()
    out["status"] = status
    out["resolution"] = resolution.status
    if resolution.status == "reused" and not resolution.message:
        out["message"] = f"Reused existing {resolution.purpose} '{resolution.name}'"
    return out


async def _emit(on_event: OnEvent, event: Dict[str, Any]) -> None:
    if on_event is None:
        return
    try:
        res = on_event(event)
        if asyncio.iscoroutine(res):
            await res
    except Exception as exc:  # noqa: BLE001
        logger.debug("progress callback failed: %s", exc)


class ToolResolver:
    def __init__(self, base_url: Optional[str] = None) -> None:
        self.base_url = (base_url or settings.TOOL_SERVICE_URL).rstrip("/")
        self.client = httpx.AsyncClient(timeout=180)
        self._secret_names: Dict[str, List[str]] = {}
        self._warned = False

    def retarget(self, url: str) -> None:
        url = (url or "").rstrip("/")
        if not url or url == self.base_url:
            return
        old = self.client
        self.base_url = url
        self.client = httpx.AsyncClient(timeout=180)
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(old.aclose())
        except RuntimeError:
            pass

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    async def _send(self, method: str, url: str, wait: Optional[float] = None, read_only: bool = False,
                    **kw: Any) -> httpx.Response:
        budget = float(settings.TOOL_SERVICE_WAIT_SECONDS if wait is None else wait)
        deadline = time.monotonic() + budget
        delay = 1.0
        while True:
            problem = ""
            try:
                resp = await self.client.request(method, url, **kw)
                if read_only and resp.status_code in _PROXY_DOWN:
                    problem = f"HTTP {resp.status_code}"
                else:
                    if self._warned:
                        logger.info("Tool Service is reachable again at %s", self.base_url)
                        self._warned = False
                    return resp
            except _NOT_SENT as exc:
                problem = type(exc).__name__
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ToolServiceUnavailable(
                    f"Tool Service unreachable at {self.base_url} ({problem}; waited {int(budget)}s for it to come back)")
            if not self._warned:
                logger.warning("Tool Service unreachable at %s (%s); retrying for up to %ss",
                               self.base_url, problem, int(budget))
                self._warned = True
            await asyncio.sleep(min(delay, remaining))
            delay = min(delay * 2, 10.0)

    async def _json(self, method: str, path: str, default: Any = None, read_only: bool = False,
                    wait: Optional[float] = None, **kw: Any) -> Any:
        try:
            resp = await self._send(method, self._url(path), wait=wait, read_only=read_only, **kw)
            if resp.status_code >= 400:
                if default is not None:
                    return default
                return {"error": f"Tool Service returned {resp.status_code}: {resp.text[:500]}"}
            return resp.json() if resp.content else {}
        except Exception as exc:  # noqa: BLE001
            if default is not None:
                return default
            return {"error": str(exc)}

    # ------------------------------------------------------------------ health
    async def health_check(self) -> bool:
        try:
            resp = await self.client.get(self._url("/health"), timeout=3)
            return resp.status_code == 200
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------ synthesis
    async def submit_job(self, spec: Dict[str, Any]) -> Dict[str, Any]:
        try:
            resp = await self._send("POST", self._url("/synthesis/jobs"), json=spec, timeout=30)
            if resp.status_code >= 400:
                return {"status": "error", "message": f"Tool Service returned {resp.status_code}: {resp.text[:500]}"}
            return resp.json()
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}

    async def await_job(self, job_id: str, on_event: OnEvent = None, timeout: float = 1200) -> Dict[str, Any]:
        deadline = time.monotonic() + timeout
        url = self._url(f"/synthesis/jobs/{job_id}/events?since=0")
        try:
            async with self.client.stream("GET", url, timeout=httpx.Timeout(timeout, connect=10)) as resp:
                if resp.status_code == 404:
                    return {"status": "failed", "message": f"Synthesis job {job_id} not found"}
                event_type = "message"
                async for line in resp.aiter_lines():
                    if time.monotonic() > deadline:
                        break
                    if line.startswith("event:"):
                        event_type = line[6:].strip()
                    elif line.startswith("data:"):
                        try:
                            data = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if event_type == "progress":
                            await _emit(on_event, data)
                        elif event_type == "result":
                            return data
                    elif not line:
                        event_type = "message"
        except Exception as exc:  # noqa: BLE001 - fall back to polling
            logger.info("synthesis event stream for %s dropped (%s); polling", job_id, exc)
        while time.monotonic() < deadline:
            try:
                resp = await self.client.get(self._url(f"/synthesis/jobs/{job_id}"), timeout=15)
                if resp.status_code == 404:
                    return {"status": "failed", "message": f"Synthesis job {job_id} not found"}
                if resp.status_code == 200:
                    job = resp.json()
                    if job.get("result") is not None and job.get("state", job.get("status")) in (
                            "done", "finished", "completed", "failed", "error", None):
                        return job["result"]
                    if job.get("state") in ("done", "finished", "completed") and job.get("result"):
                        return job["result"]
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(2)
        return {"status": "failed", "message": f"Synthesis job {job_id} did not finish in {int(timeout)}s"}

    async def run_synthesis(self, spec: Dict[str, Any], on_event: OnEvent = None) -> Dict[str, Any]:
        job = await self.submit_job(spec)
        if job.get("status") == "error" or not job.get("job_id"):
            return {"status": "failed", "message": job.get("message") or "The Tool Service did not accept the job"}
        result = await self.await_job(job["job_id"], on_event)
        if (result.get("status") == "pending_approval" and result.get("tool_id")
                and not result.get("review_required")):
            approved = await self.approve_tool(result["tool_id"])
            if not approved.get("error"):
                result = {**result, "status": "approved", "message": "Built, verified and auto-approved"}
        return result

    async def trigger_synthesis(self, name: str, description: str, parameters: Optional[Dict[str, Any]] = None,
                                required: Optional[List[str]] = None, api_details: str = "",
                                expected_output_shape: Any = None, purpose: str = "tool",
                                on_event: OnEvent = None, **v2: Any) -> Dict[str, Any]:
        """Legacy path: a v1-style spec."""
        spec: Dict[str, Any] = {
            "name": name, "description": description, "purpose": purpose,
            "parameters": parameters or {}, "required": required or [],
            "api_details": api_details or "No external API. This is a pure computation using the standard library.",
        }
        if expected_output_shape is not None:
            spec["expected_output_shape"] = expected_output_shape
        spec.update({k: v for k, v in v2.items() if v is not None})
        return await self.run_synthesis(spec, on_event)

    async def synthesize_from_task(self, task: str, purpose: str = "tool", on_event: OnEvent = None,
                                   guidance: Optional[str] = None, code_check: Any = None) -> Dict[str, Any]:
        from app.layers.codegen.pipeline import resolve_code_need

        need = CodeNeed(purpose=purpose, origin="explicit", intent=task, guidance=guidance)
        resolution = await resolve_code_need(need, on_event=on_event, code_check=code_check)
        return resolution_to_result(resolution)

    # ------------------------------------------------------------------ execution
    def _vault_values(self, name: str, names: Iterable[str]) -> Dict[str, str]:
        wanted = [n for n in dict.fromkeys(names or []) if n]
        if not wanted:
            return {}
        try:
            from app.vault import store as vault_store

            res = vault_store.resolve(wanted, consumer=_base_name(name), actor="runtime")
            values = dict(res.values)
        except Exception as exc:  # noqa: BLE001
            logger.debug("vault resolution for %s failed: %s", name, exc)
            values = {}
        if not getattr(settings, "VAULT_ENV_FALLBACK", True):
            for n in wanted:
                values.setdefault(n, "")  # stop the Tool Service falling back to its own environment
        return values

    async def execute_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None,
                           version: Any = None) -> Dict[str, Any]:
        base = _base_name(name)
        vault_on = bool(getattr(settings, "VAULT_ENABLED", True))
        body: Dict[str, Any] = {"arguments": arguments or {}}
        if version not in (None, ""):
            body["version"] = version
        sent_values: Dict[str, str] = {}
        if vault_on:
            body["vault"] = True
            known = self._secret_names.get(base)
            if known:
                sent_values = self._vault_values(base, known)
                body["secrets"] = sent_values
                body["secret_names"] = known
        try:
            resp = await self._send("POST", self._url(f"/execute/{name}"), json=body)
            if resp.status_code == 428 and vault_on:
                detail = {}
                try:
                    detail = (resp.json() or {}).get("detail") or {}
                except ValueError:
                    pass
                names = list((detail or {}).get("secrets") or []) if isinstance(detail, dict) else []
                if names:
                    self._secret_names[base] = names
                    sent_values = self._vault_values(base, names)
                    body["secrets"] = sent_values
                    body["secret_names"] = names
                    resp = await self._send("POST", self._url(f"/execute/{name}"), json=body)
            if resp.status_code != 200:
                return {"error": f"Tool Service returned {resp.status_code}: {resp.text[:1000]}"}
            result = resp.json()
        except ToolServiceUnavailable as exc:
            return {"error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"}
        if sent_values and getattr(settings, "VAULT_REDACT_RESULTS", True):
            try:
                from app.vault.redact import scrub

                result = scrub(result, sent_values)
            except Exception:  # noqa: BLE001
                pass
        return result

    # ------------------------------------------------------------------ reads
    async def get_tool(self, tool_id: Any) -> Optional[Dict[str, Any]]:
        res = await self._json("GET", f"/tools/{tool_id}", default={}, read_only=True, wait=10)
        return res or None

    async def get_tool_versions(self, name: str) -> List[Dict[str, Any]]:
        res = await self._json("GET", f"/tools/{name}/versions", default=[], read_only=True, wait=10)
        if isinstance(res, dict):
            return res.get("versions") or []
        return res or []

    async def list_tools(self, include_versions: bool = False) -> List[Dict[str, Any]]:
        path = "/tools" + ("?include_versions=true" if include_versions else "")
        res = await self._json("GET", path, default=[], read_only=True, wait=15)
        if isinstance(res, dict):
            return res.get("tools") or []
        return res or []

    async def secrets_status(self, names: Iterable[str]) -> Dict[str, Any]:
        joined = ",".join(n for n in names or [] if n)
        return await self._json("GET", f"/secrets/status?names={joined}", default={}, read_only=True, wait=10)

    async def get_pending_tools(self) -> List[Dict[str, Any]]:
        res = await self._json("GET", "/tools/pending", default=[], read_only=True, wait=10)
        if isinstance(res, dict):
            return res.get("tools") or []
        return res or []

    async def get_tool_by_content_hash(self, content_hash: str) -> Optional[Dict[str, Any]]:
        res = await self._json("GET", f"/tools/by-hash/{content_hash}", default={}, read_only=True, wait=10)
        return res or None

    async def get_tool_by_hash(self, name: str, description: str,
                               parameters: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        payload = json.dumps({"name": name, "description": description, "parameters": parameters or {}},
                             sort_keys=True)
        return await self.get_tool_by_content_hash(hashlib.sha256(payload.encode("utf-8")).hexdigest())

    # ------------------------------------------------------------------ management
    async def approve_tool(self, tool_id: Any) -> Dict[str, Any]:
        return await self._json("POST", f"/tools/{tool_id}/approve")

    async def reject_tool(self, tool_id: Any, reason: Optional[str] = None) -> Dict[str, Any]:
        return await self._json("POST", f"/tools/{tool_id}/reject", json={"reason": reason} if reason else None)

    async def delete_tool(self, tool_id: Any) -> Dict[str, Any]:
        return await self._json("DELETE", f"/tools/{tool_id}")

    async def update_tool(self, tool_id: Any, changes: Dict[str, Any]) -> Dict[str, Any]:
        return await self._json("PUT", f"/tools/{tool_id}", json=changes)

    async def activate_tool(self, tool_id: Any) -> Dict[str, Any]:
        return await self._json("POST", f"/tools/{tool_id}/activate")

    # ------------------------------------------------------------------ MCP
    async def list_mcp_servers(self) -> Any:
        return await self._json("GET", "/mcp/servers", read_only=True, wait=10)

    async def register_mcp_server(self, config: Dict[str, Any]) -> Dict[str, Any]:
        return await self._json("POST", "/mcp/servers", json=config)

    async def mcp_health_check(self) -> Dict[str, Any]:
        return await self._json("POST", "/mcp/health-check")

    async def delete_mcp_server(self, name: str) -> Dict[str, Any]:
        return await self._json("DELETE", f"/mcp/servers/{name}")

    async def disconnect_mcp_server(self, name: str) -> Dict[str, Any]:
        return await self._json("POST", f"/mcp/servers/{name}/disconnect")

    async def reconnect_mcp_server(self, name: str) -> Dict[str, Any]:
        return await self._json("POST", f"/mcp/servers/{name}/reconnect")

    async def get_mcp_server_tools(self, name: str) -> Any:
        return await self._json("GET", f"/mcp/servers/{name}/tools", read_only=True, wait=10)

    async def execute_mcp_tool(self, server: str, tool: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return await self._json("POST", f"/mcp/execute/{server}/{tool}", json={"arguments": arguments or {}})

    async def publish_tool_to_mcp(self, tool_id: Any, **options: Any) -> Dict[str, Any]:
        return await self._json("POST", f"/tools/{tool_id}/publish-mcp", json=options or None)


tool_resolver = ToolResolver()


def retarget(url: str) -> None:
    """Settings hook (``app_settings.store``): point the singleton at a new Tool Service URL."""
    tool_resolver.retarget(url)
