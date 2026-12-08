"""PDFs, Office documents and images -> per-page markdown in Document AI's shape.

Processor choice: images -> the OCR processor; PDF/DOCX/PPTX/XLSX/HTML -> Layout
Parser (Office files are supported only by Layout Parser; never sent to OCR).
Online ``process_document`` up to 20 MB / 15 pages (Layout Parser imageless mode up
to 30); larger files go through ``batch_process_documents`` with GCS input/output
(LRO, 10 min). Layout Parser returns chunks *and* blocks; blocks are used for page
fidelity. Without processor ids, or when Document AI fails, Gemini transcribes the
file (``OCR_FALLBACK_MODEL``).
"""
from __future__ import annotations

import asyncio
import base64
import logging
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings
from app.providers.errors import InvalidRequest, from_google_exception

logger = logging.getLogger(__name__)

ONLINE_MAX_BYTES = 20 * 1024 * 1024
ONLINE_MAX_PAGES = 15
IMAGELESS_MAX_PAGES = 30
PAGE_MARK = re.compile(r"<!--\s*page\s+(\d+)\s*-->", re.I)
LAYOUT_MIMES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "text/html",
}
EXT_MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".html": "text/html", ".htm": "text/html",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".bmp": "image/bmp", ".tif": "image/tiff", ".tiff": "image/tiff",
}
GEMINI_PROMPT = (
    "Transcribe this document to markdown. Start each page with <!-- page N -->. "
    "Keep tables as markdown tables."
)


def detect_mime(mime: Optional[str], filename: Optional[str]) -> str:
    m = (mime or "").split(";")[0].strip().lower()
    if m and m != "application/octet-stream":
        return m
    name = (filename or "").lower()
    for ext, value in EXT_MIME.items():
        if name.endswith(ext):
            return value
    return m or "application/octet-stream"


def _processor_for(ctx: Any, mime: str) -> Tuple[str, str]:
    """(processor id, kind) — kind is 'layout' or 'ocr'."""
    if mime.startswith("image/"):
        return (ctx.docai_ocr_processor or settings.DOCAI_OCR_PROCESSOR_ID or ""), "ocr"
    if mime in LAYOUT_MIMES:
        return (ctx.docai_layout_processor or settings.DOCAI_LAYOUT_PROCESSOR_ID or ""), "layout"
    raise InvalidRequest(message="This file type cannot be read as a document.")


def _processor_name(ctx: Any, pid: str) -> str:
    if pid.startswith("projects/"):
        return pid
    return f"projects/{ctx.project}/locations/{settings.DOCAI_LOCATION or 'us'}/processors/{pid}"


def _pdf_pages(data: bytes) -> int:
    return max(1, data.count(b"/Type /Page") - data.count(b"/Type /Pages")) if data[:4] == b"%PDF" else 1


# --------------------------------------------------------------------------- markdown builders
def _cell_text(cell: Any) -> str:
    parts = [_block_text(b) for b in getattr(cell, "blocks", None) or []]
    return " ".join(p.strip() for p in parts if p.strip()).replace("|", "\\|").replace("\n", " ")


def _block_text(block: Any) -> str:
    tb = getattr(block, "text_block", None)
    if tb is not None and (tb.text or tb.blocks):
        inner = "\n".join(_block_text(b) for b in tb.blocks or [])
        return "\n".join(x for x in (tb.text or "", inner) if x)
    return ""


def _render_block(block: Any, out: List[Tuple[int, str]]) -> None:
    page = int(getattr(getattr(block, "page_span", None), "page_start", 0) or 1)
    tb = getattr(block, "text_block", None)
    if tb is not None and (tb.text or tb.blocks):
        kind = (tb.type_ or "").lower()
        text = (tb.text or "").strip()
        if text:
            m = re.match(r"heading-(\d)", kind)
            if m:
                out.append((page, "#" * max(1, min(6, int(m.group(1)))) + " " + text))
            elif kind == "title":
                out.append((page, "# " + text))
            else:
                out.append((page, text))
        for child in tb.blocks or []:
            _render_block(child, out)
        return
    lb = getattr(block, "list_block", None)
    if lb is not None and lb.list_entries:
        ordered = (lb.type_ or "").lower() == "ordered"
        lines = []
        for i, entry in enumerate(lb.list_entries, start=1):
            text = " ".join(_block_text(b).strip() for b in entry.blocks or []).strip()
            if text:
                lines.append(f"{i}. {text}" if ordered else f"- {text}")
        if lines:
            out.append((page, "\n".join(lines)))
        return
    tbl = getattr(block, "table_block", None)
    if tbl is not None and (tbl.header_rows or tbl.body_rows):
        rows = [[_cell_text(c) for c in r.cells] for r in list(tbl.header_rows) + list(tbl.body_rows)]
        rows = [r for r in rows if any(r)]
        if rows:
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
            lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
            if tbl.caption:
                lines.insert(0, f"*{tbl.caption}*")
            out.append((page, "\n".join(lines)))


def layout_to_pages(document: Any) -> List[Dict[str, Any]]:
    items: List[Tuple[int, str]] = []
    for block in getattr(getattr(document, "document_layout", None), "blocks", None) or []:
        _render_block(block, items)
    by_page: Dict[int, List[str]] = {}
    for page, text in items:
        by_page.setdefault(page, []).append(text)
    if not by_page and getattr(document, "text", ""):
        by_page[1] = [document.text]
    return [_page(i, "\n\n".join(by_page[p])) for i, p in enumerate(sorted(by_page))]


def _anchor_text(document: Any, anchor: Any) -> str:
    text = document.text or ""
    return "".join(text[int(s.start_index or 0): int(s.end_index or 0)] for s in getattr(anchor, "text_segments", None) or [])


def ocr_to_pages(document: Any) -> List[Dict[str, Any]]:
    pages = []
    for i, page in enumerate(getattr(document, "pages", None) or []):
        paras = [_anchor_text(document, p.layout.text_anchor).strip() for p in page.paragraphs or []]
        dim = getattr(page, "dimension", None)
        pages.append(_page(i, "\n\n".join(p for p in paras if p), getattr(dim, "width", None), getattr(dim, "height", None)))
    if not pages and getattr(document, "text", ""):
        pages.append(_page(0, document.text))
    return pages


def _page(index: int, markdown: str, width: Any = None, height: Any = None) -> Dict[str, Any]:
    return {"index": index, "markdown": markdown, "images": [], "dimensions": {"dpi": 0, "height": height or 0, "width": width or 0}}


def split_pages(markdown: str) -> List[Dict[str, Any]]:
    marks = list(PAGE_MARK.finditer(markdown or ""))
    if not marks:
        return [_page(0, (markdown or "").strip())]
    pages = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(markdown)
        pages.append(_page(i, markdown[m.end():end].strip()))
    return pages


def _shape(pages: List[Dict[str, Any]], model: str, size: int) -> Dict[str, Any]:
    return {"pages": pages, "model": model, "usage_info": {"pages_processed": len(pages), "doc_size_bytes": size}}


# --------------------------------------------------------------------------- Document AI
def _process_online(ctx: Any, data: bytes, mime: str, pid: str, kind: str, imageless: bool) -> Any:
    from google.cloud import documentai as docai

    from app.providers.google import clients

    opts = None
    if kind == "layout":
        opts = docai.ProcessOptions(layout_config=docai.ProcessOptions.LayoutConfig(enable_table_annotation=False))
    req = docai.ProcessRequest(
        name=_processor_name(ctx, pid),
        raw_document=docai.RawDocument(content=data, mime_type=mime),
        process_options=opts,
        imageless_mode=imageless,
    )
    return clients.documentai(ctx).process_document(request=req, timeout=300).document


def _process_batch(ctx: Any, data: bytes, mime: str, pid: str, kind: str) -> Any:
    from google.cloud import documentai as docai
    from google.cloud import storage as gcs

    from app.providers.google import clients, storage

    run = uuid.uuid4().hex
    ws = storage.ws_prefix(ctx)
    in_path = f"{ws}/tmp/docai/{run}/input"
    out_prefix = f"{ws}/tmp/docai/{run}/output/"
    in_uri = storage._put_sync(ctx, in_path, data, mime, False)
    try:
        req = docai.BatchProcessRequest(
            name=_processor_name(ctx, pid),
            input_documents=docai.BatchDocumentsInputConfig(
                gcs_documents=docai.GcsDocuments(documents=[docai.GcsDocument(gcs_uri=in_uri, mime_type=mime)])
            ),
            document_output_config=docai.DocumentOutputConfig(
                gcs_output_config=docai.DocumentOutputConfig.GcsOutputConfig(gcs_uri=f"gs://{ctx.bucket}/{out_prefix}")
            ),
        )
        op = clients.documentai(ctx).batch_process_documents(request=req)
        op.result(timeout=600)
        client: gcs.Client = clients.storage(ctx)
        merged = docai.Document()
        layout_blocks = []
        pages = []
        texts = []
        for blob in sorted(client.list_blobs(ctx.bucket, prefix=out_prefix), key=lambda b: b.name):
            if not blob.name.endswith(".json"):
                continue
            doc = docai.Document.from_json(blob.download_as_bytes(), ignore_unknown_fields=True)
            layout_blocks.extend(doc.document_layout.blocks)
            pages.extend(doc.pages)
            texts.append(doc.text)
        merged.document_layout = docai.Document.DocumentLayout(blocks=layout_blocks)
        merged.pages = pages
        merged.text = "".join(texts)
        return merged
    finally:
        try:
            for blob in clients.storage(ctx).list_blobs(ctx.bucket, prefix=f"{ws}/tmp/docai/{run}/"):
                blob.delete()
        except Exception as exc:
            logger.debug("temporary Document AI objects not deleted: %s", exc)


async def _docai(ctx: Any, data: bytes, mime: str) -> Optional[Dict[str, Any]]:
    pid, kind = _processor_for(ctx, mime)
    if not pid:
        return None
    pages = _pdf_pages(data) if mime == "application/pdf" else 1
    online = len(data) <= ONLINE_MAX_BYTES and (pages <= ONLINE_MAX_PAGES or (kind == "layout" and pages <= IMAGELESS_MAX_PAGES))
    imageless = kind == "layout" and ONLINE_MAX_PAGES < pages <= IMAGELESS_MAX_PAGES
    if online:
        document = await asyncio.to_thread(_process_online, ctx, data, mime, pid, kind, imageless)
    else:
        document = await asyncio.to_thread(_process_batch, ctx, data, mime, pid, kind)
    built = layout_to_pages(document) if kind == "layout" else ocr_to_pages(document)
    return _shape(built, "document-ai-layout" if kind == "layout" else "document-ai-ocr", len(data))


async def _gemini(ctx: Any, data: bytes, mime: str) -> Dict[str, Any]:
    from google.genai import types

    from app.providers.google import clients, storage

    if len(data) <= ONLINE_MAX_BYTES:
        part = types.Part.from_bytes(data=data, mime_type=mime)
        tmp_uri = None
    else:
        tmp_uri = await storage.put(ctx, f"{storage.ws_prefix(ctx)}/tmp/ocr/{uuid.uuid4().hex}", data, mime)
        part = types.Part.from_uri(file_uri=tmp_uri, mime_type=mime)
    try:
        resp = await clients.genai(ctx).aio.models.generate_content(
            model=settings.OCR_FALLBACK_MODEL,
            contents=[types.Content(role="user", parts=[part, types.Part.from_text(text=GEMINI_PROMPT)])],
            config=types.GenerateContentConfig(temperature=0, http_options=types.HttpOptions(timeout=300000)),
        )
    finally:
        if tmp_uri:
            try:
                await storage.delete(ctx, tmp_uri)
            except Exception:
                pass
    return _shape(split_pages(resp.text or ""), settings.OCR_FALLBACK_MODEL, len(data))


async def process_bytes(ctx: Any, data: bytes, mime: str, filename: Optional[str] = None) -> Dict[str, Any]:
    mime = detect_mime(mime, filename)
    if not (mime.startswith("image/") or mime in LAYOUT_MIMES):
        raise InvalidRequest(message="This file type cannot be read as a document.")
    docai_error: Optional[Exception] = None
    try:
        result = await _docai(ctx, data, mime)
        if result is not None:
            return result
    except InvalidRequest:
        raise
    except Exception as exc:
        docai_error = exc
        logger.warning("Document AI failed (%s); trying Gemini", type(exc).__name__)
    gemini_mime = mime if (mime.startswith("image/") or mime in ("application/pdf", "text/html")) else None
    if gemini_mime is None:
        if docai_error is not None:
            raise from_google_exception(docai_error) from docai_error
        raise InvalidRequest(message="Office documents need the Document AI Layout Parser processor (DOCAI_LAYOUT_PROCESSOR_ID).")
    try:
        return await _gemini(ctx, data, gemini_mime)
    except Exception as exc:
        if docai_error is not None:
            raise from_google_exception(docai_error) from docai_error
        raise from_google_exception(exc) from exc


def _decode_url(url: str) -> Tuple[bytes, str]:
    if url.startswith("data:"):
        head, _, payload = url.partition(",")
        mime = head[5:].split(";")[0] or "application/octet-stream"
        return (base64.b64decode(payload) if ";base64" in head else payload.encode("utf-8")), mime
    import httpx

    r = httpx.get(url, timeout=60.0, follow_redirects=True)
    r.raise_for_status()
    return r.content, (r.headers.get("content-type") or "").split(";")[0]


async def process(ctx: Any, document: Dict[str, Any], include_image_base64: bool = False) -> Dict[str, Any]:
    """``client.ocr.process``: ``{type: document_url|image_url, ...}``."""
    dtype = document.get("type")
    if dtype == "document_url":
        url = document.get("document_url") or ""
        name = document.get("document_name")
    elif dtype == "image_url":
        ref = document.get("image_url")
        url = ref.get("url") if isinstance(ref, dict) else (ref or "")
        name = None
    else:
        raise InvalidRequest(message="This file type cannot be read as a document.")
    try:
        data, mime = await asyncio.to_thread(_decode_url, url)
    except Exception as exc:
        raise from_google_exception(exc) from exc
    return await process_bytes(ctx, data, mime, filename=name or url.rsplit("/", 1)[-1])


async def extract_markdown(ctx: Any, data: bytes, mime: str, filename: Optional[str] = None) -> str:
    """Markdown with ``<!-- page N -->`` markers (used by rag_engine)."""
    result = await process_bytes(ctx, data, mime, filename=filename)
    return "\n\n".join(f"<!-- page {p['index'] + 1} -->\n{p['markdown']}" for p in result["pages"])
