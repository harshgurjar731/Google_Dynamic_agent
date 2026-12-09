"""Pre-flight check: proves the Google project(s), credentials, APIs, models, bucket,
processors and Temporal are ready before the stack starts (and after a workspace is
added).

Usage (inside the backend image, so the same library versions are tested):
    python scripts/verify_google_setup.py [--platform | --workspace <id> | --all-workspaces] [--json] [--skip NAME ...]

``--skip temporal`` is used by deploy/gcp/deploy.sh, which runs this before Temporal is up.

Every check returns ``(ok, detail, fix)`` and catches its own errors; the script
never stops at the first failure. Exit code 0 only when every required check
passes. The only write is one probe object in the bucket, deleted at once.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

Check = Tuple[bool, str, str]

REQUIRED_APIS = [
    "aiplatform.googleapis.com",
    "storage.googleapis.com",
    "documentai.googleapis.com",
    "speech.googleapis.com",
    "cloudtrace.googleapis.com",
    "telemetry.googleapis.com",
    "logging.googleapis.com",
    "iam.googleapis.com",
    "serviceusage.googleapis.com",
]
OPTIONAL_APIS = ["modelarmor.googleapis.com"]


def _sa_email(ctx: Any) -> str:
    return getattr(ctx.credentials, "service_account_email", None) or "the runtime service account"


def check_credentials(ctx: Any) -> Check:
    import google.auth.transport.requests

    creds = ctx.credentials
    creds.refresh(google.auth.transport.requests.Request())
    return True, f"credentials refresh OK ({_sa_email(ctx)})", ""


def check_project(ctx: Any) -> Check:
    if not ctx.project:
        return False, "no project id", "set GOOGLE_CLOUD_PROJECT"
    return True, f"project {ctx.project}", ""


def _session(ctx: Any) -> Any:
    from app.providers.google import clients

    return clients.session(ctx)


def check_apis(ctx: Any) -> Check:
    missing = []
    for api in REQUIRED_APIS:
        r = _session(ctx).get(f"https://serviceusage.googleapis.com/v1/projects/{ctx.project}/services/{api}", timeout=20)
        if r.status_code != 200 or r.json().get("state") != "ENABLED":
            missing.append(api)
    if missing:
        return False, "disabled: " + ", ".join(missing), "gcloud services enable " + " ".join(missing)
    return True, f"{len(REQUIRED_APIS)} APIs enabled", ""


def check_models(ctx: Any) -> Check:
    from app.providers.google import models_catalog

    items = models_catalog.list_models(ctx)
    return (True, f"{len(items)} models listed", "") if items else (False, "model list is empty", "grant roles/aiplatform.user")


def check_generate(ctx: Any) -> Check:
    from app.config import settings
    from app.providers.google import llm

    res = asyncio.run(llm.complete(ctx, {"model": settings.ORCHESTRATOR_MODEL, "messages": [{"role": "user", "content": "Reply OK"}], "max_tokens": 16}))
    text = res.content if isinstance(res.content, str) else json.dumps(res.content)
    return True, f"{settings.ORCHESTRATOR_MODEL} answered {text[:20]!r}", ""


def check_embed(ctx: Any) -> Check:
    from app.config import settings
    from app.providers.google import embeddings

    vecs = asyncio.run(embeddings.embed(ctx, ["probe"]))
    n = len(vecs[0]) if vecs else 0
    want = int(settings.EMBED_DIMENSIONS)
    return (n == want, f"embedding has {n} floats", "" if n == want else f"check KNOWLEDGE_EMBED_MODEL supports {want} dimensions")


def check_bucket(ctx: Any) -> Check:
    from app.providers.google import clients

    bucket = clients.storage(ctx).bucket(ctx.bucket)
    if not bucket.exists():
        return False, f"bucket {ctx.bucket} not found", f"gcloud storage buckets create gs://{ctx.bucket} --location {ctx.location} --uniform-bucket-level-access (or run deploy/gcp/01_bootstrap_project.sh)"
    blob = bucket.blob(f"_probe/{uuid.uuid4().hex}")
    blob.upload_from_string(b"ok")
    blob.delete()
    return True, f"bucket {ctx.bucket} writable", ""


def check_docai(ctx: Any) -> Check:
    from app.config import settings
    from app.providers.google import clients

    ids = [p for p in (ctx.docai_layout_processor or settings.DOCAI_LAYOUT_PROCESSOR_ID, ctx.docai_ocr_processor or settings.DOCAI_OCR_PROCESSOR_ID) if p]
    if not ids:
        return True, "no Document AI processors set (Gemini OCR fallback)", ""
    client = clients.documentai(ctx)
    bad = []
    for pid in ids:
        name = pid if pid.startswith("projects/") else f"projects/{ctx.project}/locations/{settings.DOCAI_LOCATION}/processors/{pid}"
        p = client.get_processor(name=name)
        state = getattr(p.state, "name", None) or str(p.state)  # str() of the enum is its number on Python 3.11+
        if state != "ENABLED":
            bad.append(f"{pid} ({state})")
    if bad:
        return False, "processors not enabled: " + ", ".join(bad), "enable the processors or grant roles/documentai.apiUser to " + _sa_email(ctx)
    return True, f"{len(ids)} processors enabled", ""


def check_speech(ctx: Any) -> Check:
    from app.config import settings
    from app.providers.google import clients

    loc = settings.SPEECH_LOCATION or ctx.location
    # page_size is not a flattened argument: it goes in the request.
    clients.speech(ctx).list_recognizers(request={"parent": f"projects/{ctx.project}/locations/{loc}", "page_size": 1})
    return True, f"Speech-to-Text reachable in {loc}", ""


def check_model_armor(ctx: Any) -> Check:
    from app.providers.google import clients

    tmpl = ctx.model_armor_template
    if not tmpl:
        return True, "Model Armor not configured (optional)", ""
    clients.modelarmor(ctx).get_template(name=tmpl)
    return True, "Model Armor template found", ""


def check_rag(ctx: Any) -> Check:
    r = _session(ctx).get(f"https://{ctx.rag_location}-aiplatform.googleapis.com/v1/projects/{ctx.project}/locations/{ctx.rag_location}/ragCorpora?pageSize=1", timeout=30)
    if r.status_code != 200:
        return False, f"ragCorpora.list returned {r.status_code}", f"grant roles/aiplatform.user to {_sa_email(ctx)}; check RAG Engine is available in {ctx.rag_location}"
    return True, f"RAG Engine reachable in {ctx.rag_location}", ""


def check_trace(ctx: Any) -> Check:
    r = _session(ctx).post(
        f"https://cloudresourcemanager.googleapis.com/v1/projects/{ctx.project}:testIamPermissions",
        json={"permissions": ["cloudtrace.traces.patch"]}, timeout=20,
    )
    granted = (r.json() or {}).get("permissions") or [] if r.status_code == 200 else []
    if "cloudtrace.traces.patch" not in granted:
        return False, "cannot write traces", f"grant roles/cloudtrace.agent to {_sa_email(ctx)}"
    return True, "trace write permission OK", ""


def check_temporal(ctx: Any) -> Check:
    from app.config import settings
    from app.providers.temporal import client as tclient

    async def probe() -> str:
        from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest

        c = await tclient.get_client()
        await c.workflow_service.describe_namespace(DescribeNamespaceRequest(namespace=settings.TEMPORAL_NAMESPACE))
        return settings.TEMPORAL_NAMESPACE

    ns = asyncio.run(probe())
    return True, f"Temporal at {settings.TEMPORAL_ADDRESS}, namespace {ns}", ""


CHECKS: List[Tuple[str, Callable[[Any], Check], bool]] = [
    ("credentials", check_credentials, True),
    ("project", check_project, True),
    ("apis", check_apis, True),
    ("models", check_models, True),
    ("generate", check_generate, True),
    ("embeddings", check_embed, True),
    ("bucket", check_bucket, True),
    ("document_ai", check_docai, False),
    ("speech", check_speech, False),
    ("model_armor", check_model_armor, False),
    ("rag_engine", check_rag, True),
    ("trace", check_trace, True),
]


def run_checks(ctx: Any, label: str, with_temporal: bool, skip: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    rows = []
    checks = list(CHECKS) + ([("temporal", check_temporal, True)] if with_temporal else [])
    skipped = {s.strip().lower() for s in (skip or []) if s and s.strip()}
    checks = [c for c in checks if c[0].lower() not in skipped]
    for name, fn, required in checks:
        t0 = time.monotonic()
        try:
            ok, detail, fix = fn(ctx)
        except Exception as exc:
            msg = getattr(exc, "message", None) or str(exc) or type(exc).__name__
            ok, detail, fix = False, msg[:300], f"see the error; usually a missing role for {_sa_email(ctx)} or a disabled API"
        rows.append({"target": label, "check": name, "ok": ok, "required": required, "detail": detail, "fix": fix,
                     "ms": int((time.monotonic() - t0) * 1000)})
    return rows


def _contexts(args: argparse.Namespace) -> List[Tuple[str, Any]]:
    from app.providers.context import context_for_workspace, platform_context

    out: List[Tuple[str, Any]] = []
    if args.workspace:
        out.append((f"workspace {args.workspace}", context_for_workspace(args.workspace)))
    elif args.all_workspaces:
        out.append(("platform", platform_context()))
        from app.auth.context import unscoped
        from app.auth.models import Workspace
        from app.database import SessionLocal

        with unscoped():
            db = SessionLocal()
            try:
                ids = [w.id for w in db.query(Workspace).all()]
            finally:
                db.close()
        for ws in ids:
            try:
                out.append((f"workspace {ws}", context_for_workspace(ws)))
            except Exception as exc:
                print(f"workspace {ws}: no usable credentials ({exc})")
    else:
        out.append(("platform", platform_context()))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = p.add_mutually_exclusive_group()
    g.add_argument("--platform", action="store_true", help="check the platform project (default)")
    g.add_argument("--workspace", help="check one workspace's project")
    g.add_argument("--all-workspaces", action="store_true", help="check the platform and every workspace")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--skip", action="append", default=[], metavar="NAME",
                   help="skip a check by name (repeatable), for example --skip temporal")
    args = p.parse_args(argv)
    rows: List[Dict[str, Any]] = []
    try:
        targets = _contexts(args)
    except Exception as exc:
        rows.append({"target": "platform", "check": "credentials", "ok": False, "required": True, "detail": str(exc),
                     "fix": "attach a service account to the VM or set GOOGLE_APPLICATION_CREDENTIALS; set GOOGLE_CLOUD_PROJECT", "ms": 0})
        targets = []
    for i, (label, ctx) in enumerate(targets):
        rows.extend(run_checks(ctx, label, with_temporal=(i == 0), skip=args.skip))
    failed = [r for r in rows if r["required"] and not r["ok"]]
    if args.json:
        print(json.dumps({"ok": not failed, "checks": rows}, indent=2))
    else:
        for r in rows:
            mark = "OK  " if r["ok"] else ("FAIL" if r["required"] else "WARN")
            print(f"[{mark}] {r['target']:<24} {r['check']:<12} {r['detail']}")
            if not r["ok"] and r["fix"]:
                print(f"       fix: {r['fix']}")
        print(f"\n{len(rows) - len(failed)}/{len(rows)} checks passed" + ("" if not failed else f"; {len(failed)} required check(s) failed"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
