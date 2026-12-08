"""Bootstrap a packaged workflow on the target Google Cloud project.

Runs before the worker on every start (from the Dockerfile CMD and from ``run.sh``)
and is idempotent. In order it:

1. loads ``.env`` (its own directory, then the one above) without overriding the
   environment, decodes ``GOOGLE_SA_JSON_B64`` to ``/run/secrets/gcp-sa.json``
   (0400) and points ``GOOGLE_APPLICATION_CREDENTIALS`` at it;
2. seeds the package's own SQLite: ``provider_connectors`` (credentials from the
   ``CONNECTOR_*`` keys go into the vault), ``provider_agents`` (matched by name)
   and ``provider_libraries`` (RAG corpora, re-created under the source library ids,
   plus any bundled documents);
3. loads the rules and the knowledge (``seed/rules.json``, ``seed/knowledge.json``);
4. imports the database connections and query activities (``seed/databases.json``);
5. checks that the Temporal frontend answers before handing over to the worker.

``fail(message)`` prints "Bootstrap failed: <message>" and exits 1; the remote
deployer watches the worker log for that marker. The backend (``app.*``) is imported
only after the environment is loaded.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
SCOPE = "workspace"
SECRET_PATH = Path(os.environ.get("GCP_SA_PATH") or "/run/secrets/gcp-sa.json")


def fail(message: str) -> None:
    print(f"Bootstrap failed: {message}", flush=True)
    sys.exit(1)


def _load_dotenv() -> None:
    for candidate in (HERE / ".env", HERE.parent / ".env"):
        if not candidate.is_file():
            continue
        for raw in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            if key and key not in os.environ:
                os.environ[key] = value.strip().strip("'\"")
        return


def env(key: str, default: str = "") -> str:
    return (os.environ.get(key) or default).strip().strip("'\"")


def _slug(text: str) -> str:
    import re

    return re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_").upper() or "CONNECTOR"


def install_credentials() -> Dict[str, Any]:
    raw = env("GOOGLE_SA_JSON_B64")
    if not raw:
        fail("GOOGLE_SA_JSON_B64 is not set — put it in .env")
    try:
        text = base64.b64decode(raw).decode("utf-8")
        info = json.loads(text)
    except Exception:  # noqa: BLE001
        fail("GOOGLE_SA_JSON_B64 is not a base64-encoded service-account JSON key")
        raise  # unreachable
    if info.get("type") != "service_account":
        fail("GOOGLE_SA_JSON_B64 is not a service-account key")
    try:
        SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
        if SECRET_PATH.exists():
            os.chmod(SECRET_PATH, 0o600)
        SECRET_PATH.write_text(text, encoding="utf-8")
        os.chmod(SECRET_PATH, 0o400)
    except OSError as exc:
        fail(f"cannot write {SECRET_PATH}: {exc}")
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(SECRET_PATH)
    if not env("GOOGLE_CLOUD_PROJECT") and info.get("project_id"):
        os.environ["GOOGLE_CLOUD_PROJECT"] = info["project_id"]
    return info


def load_manifest() -> Dict[str, Any]:
    path = HERE / "deploy_manifest.json"
    if not path.is_file():
        fail(f"{path.name} is missing next to bootstrap_deploy.py")
    return json.loads(path.read_text(encoding="utf-8"))


def _seed(name: str) -> Optional[Any]:
    path = HERE / "seed" / name
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8") or "null")
    return data or None


# --------------------------------------------------------------------------- provider
class Bootstrap:
    def __init__(self, manifest: Dict[str, Any]) -> None:
        self.manifest = manifest
        self.ctx: Any = None
        self.ws: Optional[str] = None

    def init(self) -> None:
        from app.auth.context import set_process_workspace
        from app.auth.workers import _default_workspace_id
        from app.db_setup import prepare_database
        from app.providers.context import platform_context
        from app.providers.errors import AuthError

        prepare_database(seed_rules=True)
        self.ws = _default_workspace_id()
        set_process_workspace(self.ws)
        try:
            self.ctx = platform_context(self.ws)
        except AuthError:
            fail("Google rejected the service-account key")

    # ------------------------------------------------------------------ connectors
    def setup_connectors(self) -> Dict[str, str]:
        from app.providers.google import connectors

        wanted = self.manifest.get("connectors") or []
        ids: Dict[str, str] = {}
        if not wanted:
            return ids
        print("Connectors:", flush=True)
        existing = {c["name"]: c for c in connectors.list_connectors(self.ctx, page_size=200).get("items", [])}
        problems: List[str] = []
        for ref in wanted:
            name = ref.get("connector_name") or ref.get("name")
            slug = _slug(name)
            row = existing.get(name)
            if row is not None:
                print(f"  [reuse]  {name}", flush=True)
            elif ref.get("is_directory"):
                problems.append(f"the directory connector '{name}' is not installed — install it from Studio on this "
                                "workspace, then restart")
                continue
            else:
                if not ref.get("server"):
                    problems.append(f"the connector '{name}' has no server URL in the manifest")
                    continue
                data: Dict[str, Any] = {"name": name, "server": ref["server"], "description": ref.get("description") or "",
                                        "auth_type": ref.get("auth") or "none"}
                client_id, client_secret = env(f"CONNECTOR_{slug}_CLIENT_ID"), env(f"CONNECTOR_{slug}_CLIENT_SECRET")
                if ref.get("auth") == "oauth2" and client_id:
                    data["oauth"] = {"client_id": client_id, "client_secret": client_secret or None}
                row = connectors.create_connector(self.ctx, data)
                existing[name] = row
                print(f"  [create] {name}", flush=True)
            cid = row["id"]
            ids[name] = cid
            token = env(f"CONNECTOR_{slug}_TOKEN")
            cred_name = ref.get("credentials_name") or "default"
            if token:
                connectors.set_credentials(self.ctx, cid, SCOPE, cred_name, {"type": "bearer", "token": token})
            try:
                connectors.set_activation(self.ctx, cid, SCOPE, True)
            except Exception as exc:  # noqa: BLE001
                print(f"  ⚠ could not activate {name}: {getattr(exc, 'message', exc)}", flush=True)
            current = connectors.get_connector(self.ctx, cid)
            if not current.get("is_authenticated", True) and ref.get("auth") in ("oauth2", "bearer"):
                if ref.get("auth") == "oauth2":
                    try:
                        link = asyncio.run(connectors.get_auth_url(self.ctx, cid, cred_name, SCOPE)).get("auth_url")
                    except Exception as exc:  # noqa: BLE001
                        link = f"(could not build the sign-in link: {getattr(exc, 'message', exc)})"
                    print(f"  ACTION {name} needs a sign-in — open this link once: {link}", flush=True)
                else:
                    print(f"  ACTION {name} needs a token — set CONNECTOR_{slug}_TOKEN in .env and restart", flush=True)
        if problems:
            fail("; ".join(problems))
        return ids

    # ------------------------------------------------------------------ agents
    def provision_agents(self, connector_ids: Dict[str, str]) -> Dict[str, str]:
        from app.providers.google import agent_registry

        specs = self.manifest.get("agents") or []
        mapping: Dict[str, str] = {}
        if not specs:
            return mapping
        print("Agents:", flush=True)
        by_name: Dict[str, Dict[str, Any]] = {}
        page = 0
        while True:
            batch = agent_registry.list(self.ctx, page=page, page_size=100)
            for a in batch:
                by_name.setdefault(a.get("name"), a)
            if len(batch) < 100:
                break
            page += 1
        for spec in specs:
            name = spec.get("name")
            found = by_name.get(name)
            if found is not None:
                print(f"  [reuse]  {name}", flush=True)
            else:
                tools = list(spec.get("tool_defs") or [])
                for conn in spec.get("connectors") or []:
                    target = connector_ids.get(conn.get("connector_name"))
                    if not target:
                        continue
                    tool: Dict[str, Any] = {"type": "connector", "connector_id": target}
                    if conn.get("tool_configuration") is not None:
                        tool["tool_configuration"] = conn["tool_configuration"]
                    tools.append(tool)
                fields = {"name": name, "model": spec.get("model"), "instructions": spec.get("instructions") or "",
                          "description": spec.get("description") or "", "tools": tools,
                          "metadata": {"tier": spec.get("tier")} if spec.get("tier") else {}}
                found = agent_registry.create(self.ctx, fields)
                by_name[name] = found
                print(f"  [create] {name}", flush=True)
            if spec.get("source_agent_id"):
                mapping[spec["source_agent_id"]] = found["id"]
        return mapping

    # ------------------------------------------------------------------ libraries
    def seed_libraries(self, knowledge: Optional[Dict[str, Any]]) -> None:
        """Re-create each library's RAG corpus on this project under its source id."""
        from app.database import SessionLocal
        from app.providers.google import rag_engine
        from app.providers.models import ProviderLibrary

        lib_ids = list(self.manifest.get("graph_library_ids") or [])
        if not lib_ids:
            return
        print("Libraries:", flush=True)
        meta = {l.get("id"): l for l in ((knowledge or {}).get("libraries") or []) if isinstance(l, dict)}
        for lib_id in lib_ids:
            db = SessionLocal()
            try:
                exists = db.get(ProviderLibrary, lib_id) is not None
            finally:
                db.close()
            if exists:
                print(f"  [reuse]  {lib_id}", flush=True)
                continue
            info = meta.get(lib_id) or {}
            created = asyncio.run(rag_engine.create_library(self.ctx, info.get("name") or lib_id, info.get("description") or ""))
            db = SessionLocal()
            try:
                row = db.get(ProviderLibrary, created["id"])
                row.id = lib_id  # library ids are not re-keyed: the agents' tools point at the source id
                db.commit()
            finally:
                db.close()
            print(f"  [create] {info.get('name') or lib_id}", flush=True)
            docs = [d for d in ((knowledge or {}).get("documents") or [])
                    if isinstance(d, dict) and d.get("library_id") == lib_id and (d.get("text") or d.get("content"))]
            for d in docs:
                body = (d.get("text") or d.get("content") or "").encode("utf-8")
                fname = d.get("filename") or f"{d.get('id', 'document')}.md"
                if not fname.lower().endswith((".md", ".txt")):
                    fname += ".md"
                asyncio.run(rag_engine.upload_document(self.ctx, lib_id, fname, body, "text/markdown"))
            if docs:
                print(f"           {len(docs)} bundled document(s) queued for indexing", flush=True)


# --------------------------------------------------------------------------- seeds
def load_rules(agent_ids: Dict[str, str]) -> None:
    data = _seed("rules.json")
    if not data:
        return
    from app.services import deploy_knowledge

    print(f"Rules: {deploy_knowledge.import_rules(data, agent_ids)}", flush=True)


def load_knowledge(agent_ids: Dict[str, str]) -> None:
    data = _seed("knowledge.json")
    if not data:
        return
    from app.services import deploy_knowledge

    print(f"Knowledge: {deploy_knowledge.summary(data)}", flush=True)
    result = deploy_knowledge.import_knowledge(data, agent_ids)
    if result:
        print(f"  {result}", flush=True)


def load_databases() -> None:
    data = _seed("databases.json")
    if not data:
        return
    from app.db_connections import portable

    print("Databases:", flush=True)
    for line in portable.import_seed(data):
        print(f"  {line}", flush=True)


async def _check_temporal() -> None:
    from app.providers.temporal import client as tclient

    await asyncio.wait_for(tclient.get_client(), timeout=30)


def check_temporal() -> None:
    address = env("TEMPORAL_ADDRESS")
    if not address:
        fail("TEMPORAL_ADDRESS is not set — put it in .env")
    try:
        asyncio.run(_check_temporal())
    except Exception as exc:  # noqa: BLE001
        fail(f"cannot reach Temporal at {address} (namespace {env('TEMPORAL_NAMESPACE') or 'default'}): {exc}")
    print(f"Temporal: {address} / {env('TEMPORAL_NAMESPACE') or 'default'} reachable", flush=True)


def main() -> None:
    _load_dotenv()
    install_credentials()
    manifest = load_manifest()
    sys.path.insert(0, str(HERE))
    name = manifest.get("workflow_name") or "workflow"
    print(f"Bootstrapping '{name}' — queue {env('DEPLOYMENT_NAME') or '(unset)'}", flush=True)
    if not env("DEPLOYMENT_NAME"):
        fail("DEPLOYMENT_NAME is not set — put it in .env")
    tools = [t.get("name") for t in manifest.get("dynamic_tools") or []]
    print(f"Bundled code: {len(tools)} dynamic tool(s){': ' + ', '.join(tools) if tools else ''}; "
          f"{len(manifest.get('native_tools') or [])} native tool(s)", flush=True)
    try:
        boot = Bootstrap(manifest)
        boot.init()
        connector_ids = boot.setup_connectors()
        agent_ids = boot.provision_agents(connector_ids)
        boot.seed_libraries(_seed("knowledge.json"))
        load_rules(agent_ids)
        load_knowledge(agent_ids)
        load_databases()
        check_temporal()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        status = getattr(exc, "status", None)
        if status in (401, 403) or type(exc).__name__ == "AuthError":
            fail("Google rejected the service-account key")
        fail(f"{type(exc).__name__}: {getattr(exc, 'message', None) or exc}")
    print("Bootstrap complete.", flush=True)


if __name__ == "__main__":
    main()
