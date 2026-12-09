"""Text embeddings with ``gemini-embedding-001`` at ``EMBED_DIMENSIONS`` (1024).

1024 keeps the vector size every stored embedding already uses: never change
``EMBED_DIMENSIONS`` on an installation with stored vectors without running
``scripts/reembed_all.py``. One ``embed_content`` call per text, concurrently under
a semaphore of ``EMBED_CONCURRENCY``, results in input order, each vector
L2-normalised (Google only normalises the full 3072-dim output). A single failed
text fails the batch (callers fall back to lexical ranking). Gemini embeddings are
task-aware: documents use ``RETRIEVAL_DOCUMENT``, queries ``RETRIEVAL_QUERY``. Calls go to the regional
endpoint (``GOOGLE_CLOUD_LOCATION``): the global endpoint answers 404 for the model.
"""
from __future__ import annotations

import asyncio
import math
import uuid
from typing import Any, Dict, List, Optional

from app.config import settings
from app.providers.errors import from_google_exception


def _normalise(vec: List[float]) -> List[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm else list(vec)


async def embed(ctx: Any, texts: List[str], task: Optional[str] = "RETRIEVAL_DOCUMENT", model: Optional[str] = None) -> List[List[float]]:
    from google.genai import types

    from app.providers.google import clients

    model = model or settings.KNOWLEDGE_EMBED_MODEL
    client = clients.genai_regional(ctx)  # gemini-embedding-001 is not served on the global endpoint
    sem = asyncio.Semaphore(max(1, int(settings.EMBED_CONCURRENCY)))
    cfg = types.EmbedContentConfig(
        task_type=(task or "RETRIEVAL_DOCUMENT").upper(),
        output_dimensionality=int(settings.EMBED_DIMENSIONS),
        auto_truncate=True,
    )

    async def one(text: str) -> List[float]:
        async with sem:
            resp = await client.aio.models.embed_content(model=model, contents=text or " ", config=cfg)
        emb = (resp.embeddings or [None])[0]
        values = list(getattr(emb, "values", None) or [])
        return _normalise(values)

    try:
        return list(await asyncio.gather(*(one(t) for t in texts)))
    except Exception as exc:
        raise from_google_exception(exc) from exc


def to_response(vectors: List[List[float]], model: str, texts: List[str]) -> Dict[str, Any]:
    """The client shape ``{id, object: list, data: [{object, embedding, index}], model, usage}``."""
    tokens = sum(max(1, len(t) // 4) for t in texts)
    return {
        "id": "emb_" + uuid.uuid4().hex[:16],
        "object": "list",
        "data": [{"object": "embedding", "embedding": v, "index": i} for i, v in enumerate(vectors)],
        "model": model,
        "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
    }
