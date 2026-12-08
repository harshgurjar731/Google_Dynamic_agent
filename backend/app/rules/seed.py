"""Seed the recommended starter rules from ``rules/seed.yaml``.

Insert-if-missing, so user edits survive restarts; an edited rule is never overwritten.
``defaults_for`` exposes each shipped default for "Restore default".
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)

SEED_FILE = Path(__file__).resolve().parent / "seed.yaml"


def _entries() -> List[Dict[str, Any]]:
    try:
        data = yaml.safe_load(SEED_FILE.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read %s: %s", SEED_FILE, exc)
        return []
    return [e for e in (data.get("rules") or []) if isinstance(e, dict) and e.get("id") and e.get("type")]


def defaults_for(rule_id: str) -> Optional[Dict[str, Any]]:
    return next((e for e in _entries() if e["id"] == rule_id), None)


def load_seed() -> int:
    from app.rules import store

    added = 0
    for entry in _entries():
        try:
            if store.insert_if_missing(entry):
                added += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("Seed rule %s not added: %s", entry.get("id"), exc)
    if added:
        logger.info("Added %d recommended rule(s)", added)
    return added
