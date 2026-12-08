"""Server-side implementations of the four built-in agent tools on Google services.

Each returns a JSON-serialisable dict that becomes the tool output the agent sees;
errors are returned as ``{"error": "..."}`` to the model, never raised. Google
Search grounding results must be shown with their sources (Google's terms), so
``web_search`` always returns them.

``image_generation`` uses ``IMAGE_MODEL`` (a Gemini image model; Imagen is retired)
through ``generate_content`` with image output.
"""
from __future__ import annotations

import base64
import logging
from typing import Any, Dict, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)

_ASPECT = {
    "1024x1024": "1:1", "512x512": "1:1", "256x256": "1:1", "square": "1:1",
    "1792x1024": "16:9", "1536x1024": "3:2", "landscape": "16:9",
    "1024x1792": "9:16", "1024x1536": "2:3", "portrait": "9:16",
}


def _err(exc: Exception) -> Dict[str, Any]:
    from app.providers.errors import from_google_exception

    return {"error": from_google_exception(exc).message}


async def web_search(ctx: Any, query: str) -> Dict[str, Any]:
    from google.genai import types

    from app.providers.google import clients

    try:
        resp = await clients.genai(ctx).aio.models.generate_content(
            model=settings.ORCHESTRATOR_MODEL,
            contents=query,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                http_options=types.HttpOptions(timeout=60000),
            ),
        )
    except Exception as exc:
        return _err(exc)
    sources: List[Dict[str, Any]] = []
    for cand in getattr(resp, "candidates", None) or []:
        gm = getattr(cand, "grounding_metadata", None)
        for chunk in getattr(gm, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            if web is not None and getattr(web, "uri", None):
                sources.append({"url": web.uri, "title": getattr(web, "title", None) or web.uri})
    return {"answer": resp.text or "", "sources": sources}


async def document_library(ctx: Any, library_ids: List[str], query: str) -> Dict[str, Any]:
    from google.genai import types

    from app.providers.google import clients, rag_engine

    if not library_ids:
        return {"error": "No document library is attached to this agent."}
    try:
        contexts = await rag_engine.retrieve(ctx, library_ids, query)
    except Exception as exc:
        return _err(exc)
    if not contexts:
        return {"answer": "The libraries contain nothing relevant to this question.", "sources": []}
    numbered = []
    sources = []
    for i, c in enumerate(contexts, start=1):
        numbered.append(f"[{i}] ({c.get('filename') or c.get('source') or 'document'})\n{c.get('text', '')}")
        sources.append({"n": i, "filename": c.get("filename"), "document_id": c.get("document_id"), "library_id": c.get("library_id"), "score": c.get("score")})
    prompt = (
        "Answer the question using only the numbered excerpts below. Cite the excerpts you use "
        "with their numbers in square brackets, like [1]. If the excerpts do not answer the "
        "question, say so.\n\n" + "\n\n".join(numbered) + f"\n\nQuestion: {query}"
    )
    try:
        resp = await clients.genai(ctx).aio.models.generate_content(
            model=settings.ORCHESTRATOR_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2, http_options=types.HttpOptions(timeout=90000)),
        )
    except Exception as exc:
        return _err(exc)
    return {"answer": resp.text or "", "sources": sources}


async def code_interpreter(ctx: Any, task: str) -> Dict[str, Any]:
    from google.genai import types

    from app.providers.google import clients

    try:
        resp = await clients.genai(ctx).aio.models.generate_content(
            model=settings.ORCHESTRATOR_MODEL,
            contents=task,
            config=types.GenerateContentConfig(
                tools=[types.Tool(code_execution=types.ToolCodeExecution())],
                http_options=types.HttpOptions(timeout=120000),
            ),
        )
    except Exception as exc:
        return _err(exc)
    code: List[str] = []
    outputs: List[str] = []
    text: List[str] = []
    files: List[Dict[str, Any]] = []
    for cand in getattr(resp, "candidates", None) or []:
        for part in getattr(getattr(cand, "content", None), "parts", None) or []:
            if getattr(part, "executable_code", None) is not None:
                code.append(part.executable_code.code or "")
            elif getattr(part, "code_execution_result", None) is not None:
                outputs.append(part.code_execution_result.output or "")
            elif getattr(part, "inline_data", None) is not None:
                ref = await _store(ctx, part.inline_data.data, part.inline_data.mime_type or "application/octet-stream", "code-output")
                if ref:
                    files.append(ref)
            elif getattr(part, "text", None):
                text.append(part.text)
    return {"output": "\n".join(outputs) or "".join(text), "code": "\n\n".join(code), "files": files, "answer": "".join(text)}


async def _store(ctx: Any, data: bytes, mime: str, stem: str) -> Optional[Dict[str, Any]]:
    """Store generated bytes through the upload store (local + GCS mirror)."""
    if isinstance(data, str):
        data = base64.b64decode(data)
    ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(mime, ".bin")
    try:
        from app.services import attachments

        ref = await attachments.store_bytes(data, f"{stem}{ext}", mime)
        return dict(ref) if isinstance(ref, dict) else {"file_id": str(ref), "mime": mime}
    except Exception as exc:
        logger.debug("attachments.store_bytes unavailable (%s); storing in GCS only", exc)
    try:
        import uuid

        from app.providers.google import storage

        path = f"{storage.ws_prefix(ctx)}/generated/{uuid.uuid4().hex}{ext}"
        uri = await storage.upload_bytes(ctx, path, data, mime)
        return {"file_id": path, "url": uri, "mime": mime}
    except Exception as exc:
        logger.warning("generated file could not be stored: %s", exc)
        return None


async def image_generation(ctx: Any, prompt: str, size: Optional[str] = None) -> Dict[str, Any]:
    from google.genai import types

    from app.providers.google import clients

    aspect = _ASPECT.get((size or "").lower(), "1:1")
    try:
        resp = await clients.genai(ctx).aio.models.generate_content(
            model=settings.IMAGE_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_modalities=["IMAGE", "TEXT"],
                image_config=types.ImageConfig(aspect_ratio=aspect),
                http_options=types.HttpOptions(timeout=120000),
            ),
        )
    except Exception as exc:
        return _err(exc)
    for cand in getattr(resp, "candidates", None) or []:
        for part in getattr(getattr(cand, "content", None), "parts", None) or []:
            blob = getattr(part, "inline_data", None)
            if blob is not None and (blob.mime_type or "").startswith("image/"):
                ref = await _store(ctx, blob.data, blob.mime_type, "generated-image")
                if ref is None:
                    return {"error": "The image was generated but could not be stored."}
                return {"file_id": ref.get("file_id"), "url": ref.get("url"), "mime": blob.mime_type}
    return {"error": "The model did not return an image (it may have declined the prompt)."}


async def run(ctx: Any, name: str, args: Dict[str, Any], agent: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Dispatch a built-in call by its function name."""
    args = args or {}
    if name == "web_search":
        return await web_search(ctx, str(args.get("query") or ""))
    if name == "document_library":
        ids: List[str] = []
        for t in (agent or {}).get("tools") or []:
            if t.get("type") == "document_library":
                ids.extend(t.get("library_ids") or [])
        return await document_library(ctx, ids, str(args.get("query") or ""))
    if name == "code_interpreter":
        return await code_interpreter(ctx, str(args.get("task") or args.get("code") or ""))
    if name == "image_generation":
        return await image_generation(ctx, str(args.get("prompt") or ""), args.get("size"))
    return {"error": f"Unknown built-in tool {name}"}
