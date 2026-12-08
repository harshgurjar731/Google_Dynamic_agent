"""Re-compute every stored embedding with the configured embedding model.

Run after changing KNOWLEDGE_EMBED_MODEL or EMBED_DIMENSIONS, or after restoring
data embedded by another installation. Inside the backend container:

    docker compose -f deploy/docker-compose.yml exec backend python scripts/reembed_all.py --dry-run
    docker compose -f deploy/docker-compose.yml exec backend python scripts/reembed_all.py

Options:
    --dry-run       counts only (rows, rows with a vector, rows whose vector has the wrong size)
    --only-stale    re-embed only rows without a vector or with a vector of the wrong size
    --restart       ignore the progress file and start from the first row
    --batch N       texts per embedding call (default 64)
    --progress PATH progress file (default: reembed_progress.json next to the database)

The columns come from ``app.knowledge.embed.EMBEDDING_COLUMNS``. Rows are read in id
order and written back one transaction per batch; the progress file records the
last id done, so an interrupted run resumes (when model and dimensions are unchanged);
it is deleted when a run finishes without failures.
A batch that fails three times (backoff 2 s, 4 s, 8 s) is skipped and listed in the
report. Exit code 0 only when nothing failed. Run it in a maintenance window: ranking
mixes old and new vectors until it finishes.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RETRIES = 3
BACKOFF_SECONDS = (2, 4, 8)


def _knowledge_item_text(row: Dict[str, Any]) -> str:
    from app.knowledge.embed import item_text

    try:
        tags = json.loads(row.get("tags") or "[]")
    except (TypeError, ValueError):
        tags = []
    return item_text({"title": row.get("title"), "body": row.get("body"), "tags": tags if isinstance(tags, list) else []})


TEXT_BUILDERS: Dict[str, Callable[[Dict[str, Any]], str]] = {"item_text": _knowledge_item_text}


def _default_progress_path() -> Path:
    from app.config import settings

    url = settings.DATABASE_URL
    if url.startswith("sqlite:///"):
        return Path(url[len("sqlite:///"):]).resolve().parent / "reembed_progress.json"
    return Path.cwd() / "reembed_progress.json"


def _vector_size(raw: Any) -> int:
    if not raw:
        return 0
    try:
        return len(json.loads(raw))
    except (TypeError, ValueError):
        return -1


def _table(spec: Dict[str, str]) -> Any:
    import app.knowledge.models  # noqa: F401  registers the tables on Base.metadata
    from app.database import Base

    return Base.metadata.tables[spec["table"]]


def _key(spec: Dict[str, str]) -> str:
    return f"{spec['table']}.{spec['column']}"


def _count(engine: Any, spec: Dict[str, str], dims: int) -> Dict[str, int]:
    from sqlalchemy import select

    table = _table(spec)
    col = table.c[spec["column"]]
    out = {"rows": 0, "with_vector": 0, "wrong_size": 0}
    with engine.connect() as conn:
        for (raw,) in conn.execute(select(col)):
            out["rows"] += 1
            size = _vector_size(raw)
            if size:
                out["with_vector"] += 1
                if size != dims:
                    out["wrong_size"] += 1
    return out


async def _embed_with_retry(client: Any, texts: List[str], task: str, dims: int) -> Optional[List[List[float]]]:
    from app.knowledge.embed import embed_texts

    for attempt in range(RETRIES):
        vectors = await embed_texts(client, texts, task=task)
        if vectors and all(len(v) == dims for v in vectors):
            return vectors
        if vectors:
            raise SystemExit(f"The model returned {len(vectors[0])}-dimensional vectors, EMBED_DIMENSIONS is {dims}: "
                             "fix the configuration before re-embedding.")
        if attempt < RETRIES - 1:
            await asyncio.sleep(BACKOFF_SECONDS[attempt])
    return None


async def _reembed(engine: Any, client: Any, spec: Dict[str, str], state: Dict[str, Any], batch: int,
                   dims: int, only_stale: bool, save: Callable[[], None]) -> None:
    from sqlalchemy import bindparam, select, update

    table = _table(spec)
    build = TEXT_BUILDERS[spec["text"]]
    stmt_update = update(table).where(table.c.id == bindparam("_id")).values({spec["column"]: bindparam("_vec")})
    while True:
        with engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(
                select(table).where(table.c.id > state["last_id"]).order_by(table.c.id).limit(batch))]
        if not rows:
            return
        if only_stale:
            todo = [r for r in rows if _vector_size(r.get(spec["column"])) != dims]
        else:
            todo = rows
        if todo:
            vectors = await _embed_with_retry(client, [build(r) or " " for r in todo], spec["task"], dims)
            if vectors is None:
                state["failed"].extend(int(r["id"]) for r in todo)
                print(f"  ! batch {todo[0]['id']}..{todo[-1]['id']} failed {RETRIES} times; skipped")
            else:
                params = [{"_id": r["id"], "_vec": json.dumps([round(float(v), 6) for v in vec])}
                          for r, vec in zip(todo, vectors)]
                with engine.begin() as conn:  # one transaction per batch
                    conn.execute(stmt_update, params)
                state["done"] += len(todo)
        state["last_id"] = int(rows[-1]["id"])
        save()
        print(f"  {_key(spec)}: {state['done']} re-embedded, up to id {state['last_id']}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Re-compute every stored embedding.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only-stale", action="store_true")
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--batch", type=int, default=64)
    parser.add_argument("--progress", default="")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    from app.config import settings
    from app.database import create_tables, engine
    from app.knowledge.embed import EMBEDDING_COLUMNS

    if engine is None:
        print("The database is not available (DATABASE_URL).")
        return 1
    create_tables()
    model, dims = settings.KNOWLEDGE_EMBED_MODEL, int(settings.EMBED_DIMENSIONS)
    print(f"Model {model}, {dims} dimensions, columns: {', '.join(_key(s) for s in EMBEDDING_COLUMNS)}")
    for spec in EMBEDDING_COLUMNS:
        c = _count(engine, spec, dims)
        print(f"  {_key(spec)}: {c['rows']} rows, {c['with_vector']} with a vector, {c['wrong_size']} of the wrong size")
    if args.dry_run:
        return 0

    path = Path(args.progress) if args.progress else _default_progress_path()
    progress: Dict[str, Any] = {}
    if path.exists() and not args.restart:
        try:
            progress = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            progress = {}
        if progress.get("model") != model or progress.get("dimensions") != dims:
            progress = {}
    if not progress:
        progress = {"model": model, "dimensions": dims, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "columns": {}}
    elif progress.get("columns"):
        print(f"Resuming from {path}")

    def save() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(progress, indent=2), encoding="utf-8")

    from app.dependencies import init_provider

    client = init_provider()  # knowledge items are platform-wide: the platform credentials
    for spec in EMBEDDING_COLUMNS:
        state = progress["columns"].setdefault(_key(spec), {"last_id": 0, "done": 0, "failed": []})
        asyncio.run(_reembed(engine, client, spec, state, max(1, args.batch), dims, args.only_stale, save))
        state["finished"] = True
        save()

    failed = {k: v["failed"] for k, v in progress["columns"].items() if v.get("failed")}
    total = sum(v["done"] for v in progress["columns"].values())
    print(f"Done: {total} vectors written. Progress file: {path}")
    if failed:
        for key, ids in failed.items():
            print(f"  failed in {key}: {len(ids)} rows, ids {ids[:50]}{' ...' if len(ids) > 50 else ''}")
        print("Re-run with --restart --only-stale to retry them.")
        return 1
    path.unlink(missing_ok=True)  # finished cleanly: the next run starts from the first row
    return 0


if __name__ == "__main__":
    sys.exit(main())
