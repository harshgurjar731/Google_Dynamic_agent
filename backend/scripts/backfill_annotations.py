"""Backfill ontology annotations for the live inventory, through a reviewed file.

Usage (inside the backend container: docker compose -f deploy/docker-compose.yml exec backend ...):
    python scripts/backfill_annotations.py propose   # write app/catalog/seed/backfill_review.json
    python scripts/backfill_annotations.py show      # totals and the low-confidence entries
    python scripts/backfill_annotations.py apply     # write the reviewed file to the catalog

Agents (the first 200), connectors and tools are listed with the platform's
credentials and turned into proposals (tier, domains, capabilities). Nothing is
written to the catalog until ``apply``: review and edit the file first, especially
the "low" confidence entries (no domain matched).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any, Dict, List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


async def _gather() -> List[Dict[str, Any]]:
    from app.catalog import tagging
    from app.dependencies import get_ai_client, init_provider
    from app.services import connector_service
    from app.services.tool_resolver import tool_resolver

    init_provider()
    client = get_ai_client()  # no workspace in scope: the platform client

    async def agents() -> List[Dict[str, Any]]:
        raw = await client.agents.list_async(page=0, page_size=200)
        return [a.model_dump() if hasattr(a, "model_dump") else dict(a) for a in (raw or [])]

    async def connectors() -> List[Dict[str, Any]]:
        return (await connector_service.list_connectors(page_size=200)).get("items") or []

    agent_rows, connector_rows, tool_rows = await asyncio.gather(
        agents(), connectors(), tool_resolver.list_tools(), return_exceptions=True)
    proposals: List[Dict[str, Any]] = []
    for label, rows, propose in (("agents", agent_rows, tagging.propose_for_agents),
                                 ("connectors", connector_rows, tagging.propose_for_connectors),
                                 ("tools", tool_rows, tagging.propose_for_tools)):
        if isinstance(rows, BaseException):
            print(f"! could not list {label}: {type(rows).__name__}: {rows}")
            continue
        found = propose(list(rows or []))
        print(f"  {label}: {len(found)} proposals")
        proposals.extend(found)
    return proposals


def _show() -> int:
    from app.catalog import tagging

    if not tagging.REVIEW_PATH.exists():
        print(f"No review file at {tagging.REVIEW_PATH}; run `propose` first.")
        return 1
    data = json.loads(tagging.REVIEW_PATH.read_text(encoding="utf-8"))
    proposals = data.get("proposals") or []
    low = [p for p in proposals if p.get("confidence") == "low"]
    print(f"{len(proposals)} proposals in {tagging.REVIEW_PATH} ({len(low)} low confidence)")
    for p in low[:40]:
        print(f"  low  {p.get('subject_type'):<9} {p.get('subject_id')}  {p.get('name') or ''}")
    if len(low) > 40:
        print(f"  ... and {len(low) - 40} more")
    return 0


def main(argv: List[str]) -> int:
    from app.catalog import tagging
    from app.catalog.seed_loader import load_seed
    from app.database import create_tables

    command = argv[0] if argv else "propose"
    create_tables()
    load_seed()
    if command == "propose":
        proposals = asyncio.run(_gather())
        path = tagging.write_review(proposals)
        print(f"Wrote {len(proposals)} proposals to {path}. Review it, then run `apply`.")
        return 0
    if command == "show":
        return _show()
    if command == "apply":
        result = tagging.apply_reviewed()
        print(f"Applied: {result['subjects']} subjects, {result['annotations']} annotations, "
              f"{result['skipped']} unknown ids skipped.")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
