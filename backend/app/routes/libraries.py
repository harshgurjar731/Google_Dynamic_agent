"""Create, read, update and delete document libraries (Vertex AI RAG Engine corpora) and
their documents, including webpage import. Deleting also cleans the matching
knowledge-graph data, so an unscoped lookup can never cite a document nobody can open."""
import asyncio
from typing import Any, Awaitable, Dict, Optional

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.providers.errors import ProviderError
from app.services import delete_rules, library_service

router = APIRouter(prefix="/libraries", tags=["libraries"])


class LibraryCreate(BaseModel):
    name: str
    description: str = ""


class LibraryUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


class WebpageImport(BaseModel):
    url: str


async def _do(action: str, aw: Awaitable[Any]) -> Any:
    try:
        return await aw
    except HTTPException:
        raise
    except ProviderError as exc:
        # The readable message (str() of an SDK error is a JSON envelope) and the provider's
        # status, so a refused request reads as a 4xx with its guidance rather than a 500.
        status = getattr(exc, "status_code", None) or exc.status or 500
        raise HTTPException(status_code=int(status), detail=f"Failed to {action}: {exc.message}")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Failed to {action}: {exc}")


@router.get("")
async def list_libraries() -> Any:
    return await _do("list libraries", library_service.list_libraries())


@router.post("")
async def create_library(body: LibraryCreate) -> Any:
    return await _do("create library", library_service.create_library(body.name, body.description))


@router.put("/{library_id}")
async def update_library(library_id: str, body: LibraryUpdate) -> Any:
    return await _do("update library", library_service.update_library(library_id, body.name, body.description))


@router.delete("/{library_id}")
async def delete_library(library_id: str) -> Any:
    try:
        await asyncio.to_thread(delete_rules.check_library_deletable, library_id)
    except delete_rules.InUse as exc:
        return JSONResponse(status_code=409, content={"message": exc.message, "users": exc.users})
    result = await _do("delete library", library_service.delete_library(library_id))
    graph = await asyncio.to_thread(delete_rules.forget_in_graph, "library", library_id)
    return {**(result or {}), "graph": graph}


@router.get("/{library_id}/documents")
async def list_documents(library_id: str) -> Any:
    return await _do("list documents", library_service.list_documents(library_id))


@router.post("/{library_id}/documents")
async def upload_document(library_id: str, file: UploadFile = File(...)) -> Any:
    content = await file.read()
    return await _do("upload document", library_service.upload_document(
        library_id, file.filename or "untitled", content, file.content_type or "application/octet-stream"))


@router.post("/{library_id}/documents/webpage")
async def upload_webpage(library_id: str, body: WebpageImport) -> Any:
    return await _do("import webpage", library_service.upload_webpage(library_id, body.url))


@router.delete("/{library_id}/documents/{document_id}")
async def delete_document(library_id: str, document_id: str) -> Dict[str, Any]:
    result = await _do("delete document", library_service.delete_document(library_id, document_id))
    graph = await asyncio.to_thread(delete_rules.forget_library_document_in_graph, library_id, document_id)
    return {**(result or {}), "graph": graph}
