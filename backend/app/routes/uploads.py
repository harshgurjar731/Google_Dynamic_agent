"""File uploads: images for vision input (the older path), attachments of any supported
kind for chat messages and workflow inputs, and a report of how each file kind will be
sent to a chosen model. Agent chat runs on the conversation store, which converts audio
itself — so ``api`` switches to ``conversations`` when an ``agent_id`` is given."""
import asyncio
import base64
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, File, HTTPException, UploadFile

from app.config import settings
from app.services import attachments

router = APIRouter(prefix="/uploads", tags=["uploads"])

UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_MIME_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}


@router.post("/image")
async def upload_image(file: UploadFile = File(...)) -> Dict[str, Any]:
    ctype = (file.content_type or "").lower()
    if ctype not in ALLOWED_MIME_TYPES:
        raise HTTPException(status_code=400,
                            detail=f"Invalid file type: {ctype or 'unknown'}. Allowed: {', '.join(ALLOWED_MIME_TYPES)}")
    content = await file.read()
    max_mb = int(settings.UPLOAD_MAX_MB or 20)
    if len(content) > max_mb * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f"File too large. Max size: {max_mb}MB")
    if not content:
        raise HTTPException(status_code=400, detail="Empty file uploaded")
    ext = Path(file.filename or "").suffix.lower() or ALLOWED_MIME_TYPES[ctype]
    name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(4)}{ext}"
    await asyncio.to_thread((UPLOAD_DIR / name).write_bytes, content)
    return {"filename": name, "content_type": ctype, "size_bytes": len(content),
            "image_base64": base64.b64encode(content).decode("ascii"), "image_url": f"/uploads/{name}",
            "image_mime": ctype}


@router.post("/file")
async def upload_file(file: UploadFile = File(...)) -> Dict[str, Any]:
    content = await file.read()
    try:
        saved = await asyncio.to_thread(attachments.save, file.filename or "upload", content, file.content_type,
                                        float(settings.UPLOAD_MAX_MB or 20))
    except attachments.AttachmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if saved.get("kind") == "image":
        saved = {**saved, "image_url": saved.get("url"), "image_mime": saved.get("mime")}
    return saved


@router.get("/support")
async def upload_support(model: Optional[str] = None, agent_id: Optional[str] = None,
                         api: str = "chat") -> Dict[str, Any]:
    if agent_id:
        from app.services.workflow_engine import agent_call

        prof = await asyncio.to_thread(agent_call.profile, agent_id)
        model = (prof or {}).get("model") or model
        api = "conversations"
    return {"model": model, "api": api, "kinds": attachments.describe_support(model, api)}
