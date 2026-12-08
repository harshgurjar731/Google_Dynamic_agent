"""Best-effort embeddings for knowledge items and build goals (gemini-embedding-001).

Items are embedded with task ``RETRIEVAL_DOCUMENT`` and goals/queries with
``RETRIEVAL_QUERY`` (1024-dimensional normalised vectors). Every function returns None
on failure and ranking falls back to lexical. Repeated builds of the same goal reuse one
cached query vector.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)

# Every stored embedding: scripts/reembed_all.py re-computes these after a change of
# KNOWLEDGE_EMBED_MODEL or EMBED_DIMENSIONS. Add a row here when a new table stores vectors.
# (Industry reference items live in knowledge_items too; goal vectors are only cached.)
EMBEDDING_COLUMNS: List[Dict[str, str]] = [
    {"table": "knowledge_items", "column": "embedding", "task": "RETRIEVAL_DOCUMENT", "text": "item_text"},
]

_CACHE_MAX = 256
_CACHE: "OrderedDict[str, List[float]]" = OrderedDict()


def _vectors(res: Any) -> List[List[float]]:
    data = res.get("data") if hasattr(res, "get") else None
    return [list(d.get("embedding") or []) for d in (data or [])]


async def embed_texts(client: Any, texts: List[str], task: str = "RETRIEVAL_DOCUMENT") -> Optional[List[List[float]]]:
    if not texts:
        return []
    try:
        res = await asyncio.to_thread(client.embeddings.create, model=settings.KNOWLEDGE_EMBED_MODEL, inputs=texts,
                                      task=task)
        vectors = _vectors(res)
        if len(vectors) != len(texts) or not all(vectors):
            raise ValueError("the embedding response was incomplete")
        return vectors
    except Exception as exc:  # noqa: BLE001
        logger.info("Embedding unavailable (%s) — lexical ranking only", exc)
        return None


async def embed_query(client: Any, text: str) -> Optional[List[float]]:
    text = (text or "").strip()[:4000]
    if not text or client is None:
        return None
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if key in _CACHE:
        return _CACHE[key]
    vectors = await embed_texts(client, [text], task="RETRIEVAL_QUERY")
    if not vectors:
        return None
    _CACHE[key] = vectors[0]
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return vectors[0]


def item_text(item: Dict[str, Any]) -> str:
    return "\n".join(p for p in (item.get("title"), item.get("body"), " ".join(item.get("tags") or [])) if p)


async def embed_missing(client: Any, item_ids: Optional[Iterable[int]] = None, batch: int = 32) -> int:
    from app.knowledge import store

    ids = list(item_ids) if item_ids is not None else None
    items = [i for i in store.list_items(ids=ids, statuses=("active", "proposed")) if not i.get("has_embedding")]
    stored = 0
    for start in range(0, len(items), batch):
        chunk = items[start:start + batch]
        vectors = await embed_texts(client, [item_text(i) for i in chunk])
        if not vectors:
            break
        for item, vec in zip(chunk, vectors):
            await asyncio.to_thread(store.set_embedding, item["id"], vec)
            stored += 1
    return stored
