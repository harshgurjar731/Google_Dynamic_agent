"""Document (file) workflow inputs.

One RAG library per (workflow, input field), attached to the agents that read the input.
Run-form files are uploaded and read into text; recordings are transcribed (Chirp 2) and
never become library documents. At run time document refs are replaced by their text,
and images/recordings are listed for agent steps whose model can take them as they are.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings
from app.workflow_inputs import schema
from app.workflow_inputs.models import WorkflowInputDocument, WorkflowInputLibrary

logger = logging.getLogger(__name__)

MAX_PROMPT_CHARS = 60000
PREVIEW_CHARS = 600
_CACHE_SIZE = 32

_TEXT_CACHE: "OrderedDict[str, str]" = OrderedDict()
_LOCKS: Dict[Tuple[str, str], asyncio.Lock] = {}

_UNREADABLE = "[The text of this document could not be read here. Search the document library for it by name.]"
_TRUNCATED = ("[… document truncated here. The full document is in your document library — search it for anything "
              "beyond this point.]")


class DocumentInputError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _client() -> Any:
    from app.dependencies import get_ai_client

    return get_ai_client()


def _def_name(definition: Any) -> str:
    return definition.get("name") if isinstance(definition, dict) else getattr(definition, "name", "")


# --------------------------------------------------------------------------- records
def _library_row_dict(row: WorkflowInputLibrary) -> Dict[str, Any]:
    try:
        agents = json.loads(row.agent_ids or "[]")
    except ValueError:
        agents = []
    return {"workflow_name": row.workflow_name, "field": row.field, "library_id": row.library_id, "agent_ids": agents}


def library_for(workflow: str, field: str) -> Optional[Dict[str, Any]]:
    db = _session()
    try:
        row = (db.query(WorkflowInputLibrary)
               .filter(WorkflowInputLibrary.workflow_name == workflow, WorkflowInputLibrary.field == field).first())
        return _library_row_dict(row) if row is not None else None
    finally:
        db.close()


def libraries_of(workflow: str) -> List[Dict[str, Any]]:
    db = _session()
    try:
        rows = db.query(WorkflowInputLibrary).filter(WorkflowInputLibrary.workflow_name == workflow).all()
        return [_library_row_dict(r) for r in rows]
    finally:
        db.close()


def _save_library(workflow: str, field: str, library_id: str, agent_ids: List[str]) -> None:
    db = _session()
    try:
        row = (db.query(WorkflowInputLibrary)
               .filter(WorkflowInputLibrary.workflow_name == workflow, WorkflowInputLibrary.field == field).first())
        if row is None:
            row = WorkflowInputLibrary(workflow_name=workflow, field=field, library_id=library_id)
            db.add(row)
        row.library_id = library_id
        row.agent_ids = json.dumps(sorted(set(agent_ids)))
        db.commit()
    finally:
        db.close()


def _document_row(document_id: str) -> Optional[Dict[str, Any]]:
    db = _session()
    try:
        row = db.query(WorkflowInputDocument).filter(WorkflowInputDocument.document_id == document_id).first()
        if row is None:
            return None
        return {"workflow_name": row.workflow_name, "field": row.field, "library_id": row.library_id,
                "document_id": row.document_id, "filename": row.filename, "mime": row.mime, "size": row.size,
                "chars": row.chars}
    finally:
        db.close()


def _record_document(workflow: str, field: str, library_id: str, document_id: str, filename: str,
                     mime: Optional[str], size: Optional[int], chars: Optional[int]) -> None:
    db = _session()
    try:
        row = db.query(WorkflowInputDocument).filter(WorkflowInputDocument.document_id == document_id).first()
        if row is None:
            row = WorkflowInputDocument(document_id=document_id)
            db.add(row)
        row.workflow_name, row.field, row.library_id = workflow, field, library_id
        row.filename, row.mime, row.size, row.chars = filename, mime, size, chars
        db.commit()
    finally:
        db.close()


def _delete_document_row(document_id: str) -> None:
    db = _session()
    try:
        db.query(WorkflowInputDocument).filter(WorkflowInputDocument.document_id == document_id).delete()
        db.commit()
    finally:
        db.close()


def _forget_documents(workflow: Optional[str] = None, library_id: Optional[str] = None) -> int:
    db = _session()
    try:
        q = db.query(WorkflowInputDocument)
        if workflow is not None:
            q = q.filter(WorkflowInputDocument.workflow_name == workflow)
        if library_id is not None:
            q = q.filter(WorkflowInputDocument.library_id == library_id)
        n = q.delete()
        db.commit()
        return n
    finally:
        db.close()


def _forget_library_rows(workflow: Optional[str] = None, library_id: Optional[str] = None) -> int:
    db = _session()
    try:
        q = db.query(WorkflowInputLibrary)
        if workflow is not None:
            q = q.filter(WorkflowInputLibrary.workflow_name == workflow)
        if library_id is not None:
            q = q.filter(WorkflowInputLibrary.library_id == library_id)
        n = q.delete()
        db.commit()
        return n
    finally:
        db.close()


# --------------------------------------------------------------------------- agents
async def _real_agent_id(agent_id: str) -> Optional[str]:
    """Only agents that exist; stand-ins are never created for an input library."""
    from app.services import agent_service

    if not agent_id:
        return None
    try:
        agent = await agent_service.get_agent(_client(), agent_id)
    except Exception:  # noqa: BLE001
        return None
    return agent_id if agent else None


async def _set_attached(agent_id: str, library_id: str, attach: bool) -> bool:
    from app.services import agent_service

    try:
        client = _client()
        attached = await agent_service.current_attachments(client, agent_id) or {}
        current = list(attached.get("document_library_ids") or [])
        if attach and library_id in current:
            return True
        if not attach and library_id not in current:
            return True
        updated = current + [library_id] if attach else [x for x in current if x != library_id]
        await agent_service.update_agent(client, agent_id, {"document_library_ids": updated}, skip_rules=True)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not %s library %s %s agent %s: %s", "attach" if attach else "detach", library_id,
                       "to" if attach else "from", agent_id, exc)
        return False


async def _sync_attachments(library_id: str, wanted: List[str], had: List[str]) -> List[str]:
    real: List[str] = []
    for agent_id in wanted:
        rid = await _real_agent_id(agent_id)
        if rid:
            real.append(rid)
    for agent_id in real:
        await _set_attached(agent_id, library_id, True)
    for agent_id in had:
        if agent_id not in real:
            await _set_attached(agent_id, library_id, False)
    return real


# --------------------------------------------------------------------------- libraries
def _lock(workflow: str, field: str) -> asyncio.Lock:
    key = (workflow, field)
    lock = _LOCKS.get(key)
    if lock is None:
        lock = _LOCKS[key] = asyncio.Lock()
    return lock


async def ensure_library(definition: Any, field: str) -> Dict[str, Any]:
    from app.services import library_service

    workflow = _def_name(definition)
    spec = schema.field_by_name(definition, field)
    if spec is None or not schema.is_file_field(spec):
        raise DocumentInputError(f"'{field}' is not a document input of this workflow.", 404)
    async with _lock(workflow, field):
        existing = await asyncio.to_thread(library_for, workflow, field)
        if existing:
            library_id = existing["library_id"]
            had = existing["agent_ids"]
        else:
            label = spec.get("label") or spec.get("description") or field
            if len(label) > 60:
                label = field
            created = await library_service.create_library(f"{label} — {workflow} inputs",
                                                           f"Documents uploaded for the '{field}' input of {workflow}.")
            library_id = (created or {}).get("id")
            if not library_id:
                raise DocumentInputError("The library service did not return an id for the new library.", 502)
            had = []
        agents = await _sync_attachments(library_id, schema.consumer_agent_ids(definition, field), had)
        await asyncio.to_thread(_save_library, workflow, field, library_id, agents)
        return {"library_id": library_id, "agent_ids": agents}


async def ensure_all(definition: Any) -> List[Dict[str, Any]]:
    out = []
    for f in schema.file_fields(definition):
        try:
            out.append({"field": f["name"], **await ensure_library(definition, f["name"])})
        except Exception as exc:  # noqa: BLE001
            logger.warning("Input library for %s.%s not ready: %s", _def_name(definition), f.get("name"), exc)
    return out


# --------------------------------------------------------------------------- upload
async def _wait_for_text(client: Any, library_id: str, document_id: str) -> str:
    docs = client.libraries.documents
    attempts = max(1, int(settings.RAG_TEXT_POLL_ATTEMPTS))
    interval = min(float(settings.RAG_TEXT_POLL_SECONDS), 3.0)
    for i in range(attempts):
        st = await docs.status_async(library_id, document_id)
        state = str(st.get("processing_status") or "").lower()
        if state in ("failed", "error", "cancelled"):
            raise DocumentInputError(f"Google could not read this document ({state}).", 502)
        if state in ("completed", "done", "succeeded"):
            break
        if i == attempts - 1:
            raise DocumentInputError("The document is still being read. Try uploading it again in a minute.", 504)
        await asyncio.sleep(interval)
    text = await docs.text_content_async(library_id, document_id)
    return str(text.get("text") or "")


async def _upload_recording(definition: Any, field: str, filename: str, content: bytes, mime: str,
                            upload_id: str) -> Dict[str, Any]:
    from app.services import attachments

    workflow = _def_name(definition)
    client = _client()
    text = await asyncio.to_thread(attachments.audio_as_text, client, upload_id, filename, mime, content)
    document_id = f"upload:{upload_id}"
    _cache_text(document_id, text)
    await asyncio.to_thread(_record_document, workflow, field, "", document_id, filename, mime, len(content), len(text))
    ref = schema.make_ref("", document_id, filename, mime, len(content), upload_id=upload_id)
    return {"ref": ref, "name": filename, "mime": mime, "size": len(content), "chars": len(text),
            "preview": text[:PREVIEW_CHARS], "library_id": "", "agent_ids": []}


async def upload(definition: Any, field_name: str, filename: str, content: bytes,
                 content_type: Optional[str] = None) -> Dict[str, Any]:
    from app.services import attachments, library_service

    workflow = _def_name(definition)
    spec = schema.field_by_name(definition, field_name)
    if spec is None or not schema.is_file_field(spec):
        raise DocumentInputError(f"'{field_name}' is not a document input of this workflow.", 404)
    if not content:
        raise DocumentInputError(f"'{filename}' is empty.")
    if not schema.accepts_file(spec, filename, content_type):
        raise DocumentInputError(f"'{filename}' is not a file this input accepts. Accepted: "
                                 f"{schema.describe_accept(spec)}.")
    limit = schema.max_size_mb(spec)
    size_mb = len(content) / (1024 * 1024)
    if size_mb > limit:
        raise DocumentInputError(f"'{filename}' is {size_mb:.1f} MB; this input accepts up to {limit:g} MB.")

    mime = attachments.mime_of(filename, content_type)
    upload_id: Optional[str] = None
    try:
        saved = await asyncio.to_thread(attachments.save, filename, content, content_type, limit)
        upload_id = saved["upload_id"]
        mime = saved.get("mime") or mime
    except attachments.AttachmentError:
        upload_id = None

    if attachments.kind_of(filename, content_type) == "audio" and upload_id:
        return await _upload_recording(definition, field_name, filename, content, mime, upload_id)

    lib = await ensure_library(definition, field_name)
    library_id = lib["library_id"]
    try:
        doc = await library_service.upload_document(library_id, filename, content, mime)
    except Exception as exc:  # noqa: BLE001
        raise DocumentInputError(f"Could not store '{filename}' in the input library: {exc}", 502) from exc
    document_id = (doc or {}).get("id")
    if not document_id:
        raise DocumentInputError(f"Could not store '{filename}' in the input library: no document id was returned.",
                                 502)

    async def _drop() -> None:
        try:
            await library_service.delete_document(library_id, document_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not remove unreadable document %s: %s", document_id, exc)

    try:
        text = await _wait_for_text(_client(), library_id, document_id)
    except DocumentInputError as exc:
        await _drop()
        raise DocumentInputError(f"Could not read '{filename}': {exc.message}", 502) from exc
    except Exception as exc:  # noqa: BLE001
        await _drop()
        raise DocumentInputError(f"Could not read '{filename}': {exc}", 502) from exc
    if not text.strip():
        await _drop()
        raise DocumentInputError(f"No text could be read from '{filename}'. If it is a scan, try a clearer copy.")
    _cache_text(document_id, text)
    await asyncio.to_thread(_record_document, workflow, field_name, library_id, document_id, filename, mime,
                            len(content), len(text))
    ref = schema.make_ref(library_id, document_id, filename, mime, len(content), upload_id=upload_id)
    return {"ref": ref, "name": filename, "mime": mime, "size": len(content), "chars": len(text),
            "preview": text[:PREVIEW_CHARS], "library_id": library_id, "agent_ids": lib["agent_ids"]}


async def remove_upload(definition: Any, field: str, document_id: str) -> Dict[str, Any]:
    from app.services import library_service

    workflow = _def_name(definition)
    row = await asyncio.to_thread(_document_row, document_id)
    if row is None or row["workflow_name"] != workflow or row["field"] != field:
        raise DocumentInputError("That document was not uploaded for this input.", 404)
    if row["library_id"]:
        try:
            await library_service.delete_document(row["library_id"], document_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not delete document %s from Google Cloud: %s", document_id, exc)
    await asyncio.to_thread(_delete_document_row, document_id)
    _TEXT_CACHE.pop(document_id, None)
    return {"deleted": True, "document_id": document_id}


def check_refs(workflow: str, field: str, refs: List[Dict[str, Any]]) -> List[str]:
    problems: List[str] = []
    for ref in refs or []:
        name = ref.get("name") or ref.get("document_id") or "document"
        row = _document_row(str(ref.get("document_id") or ""))
        if row is None or row["workflow_name"] != workflow:
            problems.append(f"'{name}' is not an uploaded document (it may have been deleted)")
        elif row["field"] != field:
            problems.append(f"'{name}' was uploaded for a different input")
    return problems


# --------------------------------------------------------------------------- run time
def _cache_text(document_id: str, text: str) -> None:
    _TEXT_CACHE[document_id] = text
    _TEXT_CACHE.move_to_end(document_id)
    while len(_TEXT_CACHE) > _CACHE_SIZE:
        _TEXT_CACHE.popitem(last=False)


def _text_of(ref: Dict[str, Any]) -> Optional[str]:
    document_id = str(ref.get("document_id") or "")
    if document_id in _TEXT_CACHE:
        _TEXT_CACHE.move_to_end(document_id)
        return _TEXT_CACHE[document_id]
    client = _client()
    try:
        if document_id.startswith("upload:"):
            from app.services import attachments

            upload_id = ref.get("upload_id") or document_id.split(":", 1)[1]
            if not attachments.exists(upload_id):
                return None
            content = attachments.load(upload_id)
            text = attachments.audio_as_text(client, upload_id, ref.get("name") or upload_id,
                                             ref.get("mime") or attachments.mime_of(upload_id, None), content)
        else:
            res = client.libraries.documents.text_content(ref.get("library_id"), document_id)
            text = str(res.get("text") or "")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read the text of document %s: %s", document_id, exc)
        return None
    if text:
        _cache_text(document_id, text)
    return text or None


def _render(refs: List[Dict[str, Any]]) -> str:
    parts = []
    for ref in refs:
        text = _text_of(ref)
        parts.append(f"[Document: {ref.get('name') or 'document'}]\n{text if text else _UNREADABLE}")
    joined = "\n\n".join(parts)
    if len(joined) > MAX_PROMPT_CHARS:
        joined = joined[:MAX_PROMPT_CHARS] + "\n\n" + _TRUNCATED
    return joined


def _reads(step: Any, key: str) -> bool:
    def get(k: str) -> Any:
        return step.get(k) if isinstance(step, dict) else getattr(step, k, None)

    config = get("config") or {}
    texts = [config.get("query_template"), config.get("query"), get("input_records")]
    pattern = re.compile(r"\{\{\s*" + re.escape(key) + r"\s*(?:[.|}])")
    return any(pattern.search(t if isinstance(t, str) else json.dumps(t, default=str)) for t in texts if t)


def native_attachments(step: Any, variables: Dict[str, Any]) -> List[Dict[str, Any]]:
    from app.services import attachments

    out: List[Dict[str, Any]] = []
    for key, value in (variables or {}).items():
        if not schema.holds_documents(value) or not _reads(step, key):
            continue
        for ref in schema.document_refs(value):
            upload_id = ref.get("upload_id")
            if not upload_id:
                continue
            kind = attachments.kind_of(ref.get("name") or upload_id, ref.get("mime"))
            if kind in schema.NATIVE_GROUPS and attachments.exists(upload_id):
                out.append({"upload_id": upload_id, "filename": ref.get("name") or upload_id, "kind": kind,
                            "mime": ref.get("mime") or attachments.mime_of(upload_id, None)})
    return out


def materialise(variables: Dict[str, Any]) -> Dict[str, Any]:
    keys = [k for k, v in (variables or {}).items() if schema.holds_documents(v)]
    if not keys:
        return variables
    out = dict(variables)
    for k in keys:
        out[k] = _render(schema.document_refs(variables[k]))
    return out


# --------------------------------------------------------------------------- retention
async def forget_workflow(workflow: str) -> None:
    from app.services import library_service

    for lib in await asyncio.to_thread(libraries_of, workflow):
        try:
            await library_service.delete_library(lib["library_id"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not delete input library %s: %s", lib["library_id"], exc)
    await asyncio.to_thread(_forget_documents, workflow, None)
    await asyncio.to_thread(_forget_library_rows, workflow, None)


def forget_agent(agent_id: str) -> int:
    """Detach a deleted agent from the input-library records (sync, best effort)."""
    db = _session()
    changed = 0
    try:
        for row in db.query(WorkflowInputLibrary).all():
            try:
                agents = json.loads(row.agent_ids or "[]")
            except ValueError:
                agents = []
            if agent_id in agents:
                row.agent_ids = json.dumps([a for a in agents if a != agent_id])
                changed += 1
        db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not forget agent %s in input libraries: %s", agent_id, exc)
    finally:
        db.close()
    return changed


def forget_library(library_id: str) -> None:
    """A library was deleted elsewhere: drop its rows (sync, best effort)."""
    try:
        _forget_documents(None, library_id)
        _forget_library_rows(None, library_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not forget input library %s: %s", library_id, exc)
