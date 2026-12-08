"""Files people hand to a model: images, audio, PDF and Office documents, and text.

Stores uploads, decides per model and per API whether each kind is sent natively or
converted to text (OCR via Document AI, transcription, a description of what is heard),
and builds the message content chunks. Attachments travel as references
(``{"type": "attachment", "upload_id"}``) and are resolved here, so stored conversations
and workflow inputs never hold the file itself. Capabilities come from
``providers.google.models_catalog.capabilities(model)``.
"""
from __future__ import annotations

import base64
import logging
import os
import re
import secrets
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

logger = logging.getLogger(__name__)

FILE_TYPES: Dict[str, tuple] = {
    ".png": ("image", "image/png"), ".jpg": ("image", "image/jpeg"), ".jpeg": ("image", "image/jpeg"),
    ".webp": ("image", "image/webp"), ".gif": ("image", "image/gif"),
    ".mp3": ("audio", "audio/mpeg"), ".wav": ("audio", "audio/wav"), ".m4a": ("audio", "audio/mp4"),
    ".ogg": ("audio", "audio/ogg"), ".flac": ("audio", "audio/flac"), ".webm": ("audio", "audio/webm"),
    ".aac": ("audio", "audio/aac"),
    ".pdf": ("document", "application/pdf"),
    ".docx": ("document", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ".pptx": ("document", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    ".xlsx": ("document", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ".txt": ("text", "text/plain"), ".md": ("text", "text/markdown"), ".csv": ("text", "text/csv"),
    ".json": ("text", "application/json"), ".yaml": ("text", "application/yaml"),
    ".yml": ("text", "application/yaml"), ".html": ("text", "text/html"), ".xml": ("text", "application/xml"),
    ".log": ("text", "text/plain"),
}
_MIME_KIND = {mime: kind for kind, mime in FILE_TYPES.values()}

MAX_TEXT_CHARS = 100000
OCR_MODEL = "document-ai-layout"
TRANSCRIBE_MODEL = "chirp_2"
LISTEN_MODEL = "chirp_2"

UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"
_ID_RE = re.compile(r"^[0-9]{8}_[0-9]{6}_[0-9a-f]{8}\.[a-z0-9]{2,5}$")

_INTRO = ('[Attached {what}: "{name}". {why}]\n{result}\n[End of "{name}". This is the content of the attached '
          'file — use it to answer; do not say that no file was attached.]')

_LISTEN_PROMPT = ("Listen to this recording and describe only what you actually hear — sounds, voices, music, "
                  "noise, silence. Do not guess a setting you cannot hear. Two or three plain sentences.")

_REFUSED: Dict[str, Set[str]] = {}
_converted: Dict[str, str] = {}
_lock = threading.Lock()


class AttachmentError(Exception):
    """A problem the person can fix (wrong type, too large, gone)."""


# --------------------------------------------------------------------------- types
def _ext(filename: str) -> str:
    return os.path.splitext(filename or "")[1].lower()


def kind_of(filename: str, mime: Optional[str] = None) -> Optional[str]:
    hit = FILE_TYPES.get(_ext(filename))
    if hit:
        return hit[0]
    m = (mime or "").split(";", 1)[0].strip().lower()
    if m in _MIME_KIND:
        return _MIME_KIND[m]
    for prefix, kind in (("image/", "image"), ("audio/", "audio"), ("text/", "text")):
        if m.startswith(prefix):
            return kind
    return None


def mime_of(filename: str, mime: Optional[str] = None) -> str:
    hit = FILE_TYPES.get(_ext(filename))
    if hit:
        return hit[1]
    return (mime or "").split(";", 1)[0].strip() or "application/octet-stream"


def accepted_extensions(kinds: Optional[Iterable[str]] = None) -> List[str]:
    wanted = set(kinds) if kinds else None
    return [ext for ext, (kind, _) in FILE_TYPES.items() if wanted is None or kind in wanted]


# --------------------------------------------------------------------------- storage
def save(filename: str, content: bytes, mime: Optional[str] = None, max_mb: float = 20) -> Dict[str, Any]:
    kind = kind_of(filename, mime)
    if kind is None:
        raise AttachmentError(f"'{filename}' is not a supported file type. Attach an image, audio, a PDF or Office "
                              f"document, or a text file.")
    if not content:
        raise AttachmentError(f"'{filename}' is empty.")
    size_mb = len(content) / (1024 * 1024)
    if size_mb > max_mb:
        raise AttachmentError(f"'{filename}' is {size_mb:.1f} MB; the limit is {max_mb:g} MB.")
    ext = _ext(filename)
    if not ext or ext not in FILE_TYPES:
        ext = next((e for e, (k, m) in FILE_TYPES.items() if m == mime_of(filename, mime)), ".bin")
    upload_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(4)}{ext}"
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (UPLOAD_DIR / upload_id).write_bytes(content)
    return {"upload_id": upload_id, "filename": filename, "kind": kind, "mime": mime_of(filename, mime),
            "size": len(content), "url": f"/uploads/{upload_id}"}


def exists(upload_id: str) -> bool:
    return bool(upload_id) and bool(_ID_RE.match(upload_id)) and (UPLOAD_DIR / upload_id).is_file()


def load(upload_id: str) -> bytes:
    if not upload_id or not _ID_RE.match(upload_id):
        raise AttachmentError("That attachment reference is not valid.")
    path = UPLOAD_DIR / upload_id
    if not path.is_file():
        raise AttachmentError("The attachment is no longer available — attach it again.")
    return path.read_bytes()


# --------------------------------------------------------------------------- support
def _caps(model: Optional[str]) -> Dict[str, Any]:
    try:
        from app.providers.google import models_catalog

        return models_catalog.capabilities(model)
    except Exception:  # noqa: BLE001
        return {}


def support(model: Optional[str], api: str = "chat") -> Dict[str, str]:
    caps = _caps(model)
    refused = _REFUSED.get(model or "", set())
    known = bool(caps)
    image = (caps.get("vision", False) or not known) and "image" not in refused
    audio = bool(caps.get("audio")) and api != "conversations" and "audio" not in refused
    document = "document" not in refused
    return {"image": "native" if image else "text", "audio": "native" if audio else "text",
            "document": "native" if document else "text", "text": "native"}


_REFUSAL_RE = re.compile(r"\b(image|audio|document)\s+(?:input|inputs|content)?\s*(?:is|are)\s+not\s+"
                         r"(?:enabled|supported)", re.I)


def refused_kinds(exc: Any) -> Set[str]:
    return {m.group(1).lower() for m in _REFUSAL_RE.finditer(str(exc or ""))}


def remember_refusal(model: Optional[str], kinds: Iterable[str]) -> None:
    with _lock:
        _REFUSED.setdefault(model or "", set()).update(k for k in kinds if k)


def describe_support(model: Optional[str], api: str = "chat") -> Dict[str, Dict[str, Any]]:
    modes = support(model, api)
    return {kind: {"mode": mode, "extensions": accepted_extensions([kind])} for kind, mode in modes.items()}


# --------------------------------------------------------------------------- conversions
def _data_uri(mime: str, content: bytes) -> str:
    return f"data:{mime};base64,{base64.b64encode(content).decode('ascii')}"


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _ocr(client: Any, upload_id: str, name: str, kind: str, mime: str, content: bytes) -> str:
    key = f"ocr:{upload_id}"
    if key in _converted:
        return _converted[key]
    uri = _data_uri(mime, content)
    doc = {"type": "image_url", "image_url": uri} if kind == "image" else \
        {"type": "document_url", "document_url": uri, "document_name": name}
    res = client.ocr.process(model=OCR_MODEL, document=doc)
    pages = _get(res, "pages") or []
    text = "\n\n".join((_get(p, "markdown") or "") for p in pages).strip()
    _converted[key] = text
    return text


def _transcribe(client: Any, upload_id: str, name: str, content: bytes) -> str:
    key = f"stt:{upload_id}"
    if key in _converted:
        return _converted[key]
    res = client.audio.transcriptions.complete(model=TRANSCRIBE_MODEL,
                                               file={"file_name": name, "content": content})
    text = (_get(res, "text") or "").strip()
    _converted[key] = text
    return text


def _listen(client: Any, upload_id: str, name: str, mime: str, content: bytes) -> str:
    key = f"listen:{upload_id}"
    if key in _converted:
        return _converted[key]
    fmt = (mime.split("/", 1)[-1] or "wav").replace("mpeg", "mp3")
    messages = [{"role": "user", "content": [
        {"type": "text", "text": _LISTEN_PROMPT},
        {"type": "input_audio", "input_audio": {"data": base64.b64encode(content).decode("ascii"), "format": fmt}},
    ]}]
    res = client.chat.complete(model=LISTEN_MODEL, messages=messages, max_tokens=300, temperature=0)
    choices = _get(res, "choices") or []
    content = _get(_get(choices[0], "message"), "content") if choices else ""
    try:
        from app.llm_routes import extract_text

        text = extract_text(content)  # the message content (a string or chunks), never the whole response
    except Exception:  # noqa: BLE001
        text = content if isinstance(content, str) else ""
    text = (text or "").strip()
    _converted[key] = text
    return text


def audio_as_text(client: Any, upload_id: str, name: str, mime: str, content: bytes) -> str:
    transcript = _transcribe(client, upload_id, name, content)
    if transcript:
        return _INTRO.format(what="audio", name=name, why="It was transcribed to text for you.", result=transcript)
    try:
        heard = _listen(client, upload_id, name, mime, content)
    except Exception as exc:  # noqa: BLE001
        heard = f"(Could not describe the recording: {exc})"
    result = f"There is no speech in this recording. What can be heard: {heard}"
    return _INTRO.format(what="audio", name=name, why="A speech-to-text pass found no speech in it.", result=result)


def audio_note(client: Any, upload_id: str, name: str, content: bytes) -> str:
    note = f'[Attached audio: "{name}".]'
    try:
        transcript = _transcribe(client, upload_id, name, content)
    except Exception:  # noqa: BLE001
        return note
    if not transcript:
        note += (" A speech-to-text pass found no speech in it. If asked for a transcript, say there is no speech "
                 "and describe what you hear instead.")
    return note


def _apply_force(modes: Dict[str, str], force_text: Any) -> Dict[str, str]:
    """``force_text``: True converts every non-text kind; an iterable converts those kinds."""
    if force_text is True:
        return {k: "text" for k in modes}
    if force_text and not isinstance(force_text, (str, bytes)):
        for k in force_text:
            modes[k] = "text"
    elif isinstance(force_text, str) and force_text:
        modes[force_text] = "text"
    return modes


def _text_file(name: str, content: bytes) -> str:
    text = None
    for enc in ("utf-8", "utf-16", "latin-1"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    text = text or ""
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS] + f"\n[… truncated: the file has {len(text)} characters; the first " \
                                       f"{MAX_TEXT_CHARS} are shown.]"
    return text


def chunks_for(client: Any, attachment: Dict[str, Any], model: Optional[str], api: str = "chat",
                     force_text: Any = None) -> List[Dict[str, Any]]:
    upload_id = attachment.get("upload_id") or ""
    name = attachment.get("filename") or attachment.get("name") or upload_id
    try:
        content = load(upload_id)
        kind = attachment.get("kind") or kind_of(name or upload_id, attachment.get("mime")) or kind_of(upload_id)
        mime = attachment.get("mime") or mime_of(name or upload_id)
        if kind_of(upload_id):
            mime = mime_of(upload_id, mime)
        modes = _apply_force(support(model, api), force_text)
        if kind == "text":
            return [{"type": "text", "text": f'[Attached file: "{name}"]\n{_text_file(name, content)}'}]
        if kind == "image" and modes["image"] == "native":
            return [{"type": "image_url", "image_url": _data_uri(mime, content)}]
        if kind == "audio" and modes["audio"] == "native":
            fmt = (mime.split("/", 1)[-1] or "wav").replace("mpeg", "mp3")
            return [{"type": "text", "text": audio_note(client, upload_id, name, content)},
                    {"type": "input_audio",
                     "input_audio": {"data": base64.b64encode(content).decode("ascii"), "format": fmt}}]
        if kind == "document" and modes["document"] == "native":
            return [{"type": "document_url", "document_url": _data_uri(mime, content), "document_name": name}]
        if kind == "audio":
            return [{"type": "text", "text": audio_as_text(client, upload_id, name, mime, content)}]
        if kind in ("image", "document"):
            text = _ocr(client, upload_id, name, kind, mime, content)
            what = "image" if kind == "image" else "document"
            why = ("This model cannot see images, so its text was extracted for you." if kind == "image"
                   else "Its text was extracted for you.")
            return [{"type": "text", "text": _INTRO.format(what=what, name=name, why=why,
                                                           result=text or "(no text was found in it)")}]
        return [{"type": "text", "text": f"[{name}: unsupported attachment type]"}]
    except AttachmentError as exc:
        return [{"type": "text", "text": f"[{name}: {exc}]"}]
    except Exception as exc:  # noqa: BLE001
        logger.info("attachment %s could not be read: %s", upload_id, exc)
        return [{"type": "text", "text": f"[{name} could not be read: {exc}]"}]


def resolve_content(client: Any, content: Any, model: Optional[str], api: str = "chat",
                          force_text: Any = None) -> Any:
    if not isinstance(content, list):
        return content
    modes = _apply_force(support(model, api), force_text)
    out: List[Dict[str, Any]] = []
    for chunk in content:
        if not isinstance(chunk, dict):
            out.append(chunk)
            continue
        ctype = chunk.get("type")
        if ctype == "attachment":
            out.extend(chunks_for(client, chunk, model, api, force_text))
        elif ctype == "image_url" and modes["image"] != "native":
            out.append({"type": "text", "text": "[An image was attached; this model cannot see images.]"})
        else:
            out.append(chunk)
    if out and all(isinstance(c, dict) and c.get("type") == "text" for c in out):
        return "\n\n".join(c.get("text") or "" for c in out)
    return out


def resolve_messages(client: Any, messages: List[Dict[str, Any]], model: Optional[str], api: str = "chat",
                           force_text: Any = None) -> List[Dict[str, Any]]:
    out = []
    for m in messages or []:
        if isinstance(m, dict) and isinstance(m.get("content"), list):
            m = {**m, "content": resolve_content(client, m["content"], model, api, force_text)}
        out.append(m)
    return out


def has_attachments(messages: Any) -> bool:
    for m in messages or []:
        content = m.get("content") if isinstance(m, dict) else None
        if isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get("type") in ("attachment", "image_url", "input_audio", "document_url"):
                    return True
    return False
