"""Turns any knowledge source into markdown with page markers.

Document AI (Gemini OCR fallback) for PDFs, images and Office files, with local parsers
(pypdf, python-docx) as a fallback; URLs are fetched; text formats are decoded as they
are. Page markers survive into distillation so every item can cite its page.
``from_url`` fetches any http(s) URL the user supplies (admin feature; no SSRF guard).
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
from typing import Any, Optional, Tuple

from app.config import settings

TEXT_TYPES = {".txt", ".md", ".markdown", ".json", ".yaml", ".yml", ".csv", ".tsv", ".html", ".htm", ".xml"}
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
OCR_TYPES = {".pdf", ".docx", ".pptx", ".doc", ".ppt"} | IMAGE_TYPES
_MIME = {".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
         ".doc": "application/msword", ".ppt": "application/vnd.ms-powerpoint", ".png": "image/png",
         ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
         ".tif": "image/tiff", ".tiff": "image/tiff"}


class ExtractionError(ValueError):
    pass


def _page_marker(n: int) -> str:
    return f"<!-- page {n} -->"


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = data.decode(enc)
            if enc == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return text
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("utf-8", errors="replace")


def _html_text(html: str) -> Tuple[str, Optional[str]]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        tag.decompose()
    title = soup.title.get_text(strip=True) if soup.title else None
    text = soup.get_text("\n")
    lines = [l.strip() for l in text.splitlines()]
    return "\n".join(l for l in lines if l), title


def _pages_markdown(response: Any) -> str:
    pages = response.get("pages") if hasattr(response, "get") else None
    parts = []
    for i, p in enumerate(pages or []):
        md = (p.get("markdown") if hasattr(p, "get") else "") or ""
        parts.append(f"{_page_marker(i + 1)}\n{md.strip()}")
    return "\n\n".join(parts).strip()


async def _ocr(client: Any, document: dict) -> Tuple[str, str]:
    res = await asyncio.to_thread(client.ocr.process, document=document, model=settings.KNOWLEDGE_OCR_MODEL,
                                  table_format="markdown")
    model = str(res.get("model") or "") if hasattr(res, "get") else ""
    return _pages_markdown(res), ("document_ai" if model.startswith("document-ai") else "gemini_ocr")


def _local_pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n\n".join(f"{_page_marker(i + 1)}\n{(p.extract_text() or '').strip()}" for i, p in enumerate(reader.pages))


def _local_docx(data: bytes) -> str:
    import docx

    d = docx.Document(io.BytesIO(data))
    out = []
    for block in d.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = next((p for p in d.paragraphs if p._p is block), None)
            if para is None or not para.text.strip():
                continue
            style = (para.style.name or "").lower() if para.style is not None else ""
            if style.startswith("heading"):
                level = "".join(ch for ch in style if ch.isdigit()) or "1"
                out.append("#" * min(int(level), 6) + " " + para.text.strip())
            else:
                out.append(para.text.strip())
        elif tag == "tbl":
            table = next((t for t in d.tables if t._tbl is block), None)
            if table is None:
                continue
            for row in table.rows:
                out.append("| " + " | ".join(c.text.strip().replace("\n", " ") for c in row.cells) + " |")
    return "\n\n".join(out)


async def from_bytes(client: Any, data: bytes, filename: str, content_type: Optional[str] = None) -> Tuple[str, str]:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in TEXT_TYPES:
        text = _decode(data)
        if ext in (".html", ".htm"):
            return _html_text(text)[0], "html"
        if ext == ".json":
            try:
                return json.dumps(json.loads(text), indent=2, ensure_ascii=False), "json"
            except ValueError:
                return text, "text"
        return text, "text"
    if ext not in OCR_TYPES:
        raise ExtractionError(f"Unsupported file type '{ext or filename}'.")
    mime = content_type or _MIME.get(ext, "application/octet-stream")
    url = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    document = ({"type": "image_url", "image_url": url} if ext in IMAGE_TYPES
                else {"type": "document_url", "document_url": url, "document_name": filename})
    error: Optional[Exception] = None
    try:
        markdown, method = await _ocr(client, document)
        if markdown.strip():
            return markdown, method
    except Exception as exc:  # noqa: BLE001
        error = exc
    try:
        if ext == ".pdf":
            return await asyncio.to_thread(_local_pdf, data), "pypdf"
        if ext == ".docx":
            return await asyncio.to_thread(_local_docx, data), "python-docx"
    except Exception as exc:  # noqa: BLE001
        error = exc
    raise ExtractionError(f"Could not read '{filename}': {error or 'no text was found'}")


async def from_url(client: Any, url: str) -> Tuple[str, str, Optional[str]]:
    import httpx

    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        raise ExtractionError("Only http and https URLs can be read.")
    name = url.rstrip("/").rsplit("/", 1)[-1] or url
    if url.lower().split("?", 1)[0].endswith(".pdf"):
        try:
            markdown, method = await _ocr(client, {"type": "document_url", "document_url": url,
                                                   "document_name": name})
            if markdown.strip():
                return markdown, method, name
        except Exception:  # noqa: BLE001
            pass
    async with httpx.AsyncClient(follow_redirects=True, timeout=30,
                                 headers={"User-Agent": "Mozilla/5.0 (knowledge ingestion)"}) as http:
        resp = await http.get(url)
        resp.raise_for_status()
    ctype = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if ctype == "application/pdf":
        fname = name if name.lower().endswith(".pdf") else name + ".pdf"
        markdown, method = await from_bytes(client, resp.content, fname, ctype)
        return markdown, method, name
    text, title = _html_text(resp.text)
    return text, "web", title
