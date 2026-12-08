"""Structural validation plus the workflow rules plus activity argument shapes.

The workflow routes (live validation and publish), the revision pipeline and the
planner's review all use this, so a workflow is judged the same way wherever it is
changed. Inventory failures degrade to the structural result.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from app.services.workflow_engine.models import ValidationIssue, ValidationResponse, WorkflowDefinition
from app.services.workflow_engine.validation import _finalise, validate_workflow

logger = logging.getLogger(__name__)

_LISTING_TTL = 30.0
_listing_cache: Dict[str, Any] = {"at": 0.0, "catalog": None}


async def _activity_catalog() -> Dict[str, Dict[str, Any]]:
    from app.services.workflow_engine.argument_shapes import catalog_from_listing

    now = time.monotonic()
    if now - _listing_cache["at"] < _LISTING_TTL and _listing_cache["catalog"] is not None:
        return _listing_cache["catalog"]
    try:
        from app.services.tool_resolver import tool_resolver

        tools = await asyncio.wait_for(tool_resolver.list_tools(), timeout=3)
    except Exception as exc:  # noqa: BLE001 - remembered for the TTL
        logger.debug("activity listing unavailable: %s", exc)
        tools = None
    if not tools:
        # failed or empty (unreachable): remember the miss, keep any earlier catalogue
        _listing_cache["at"] = now
        if _listing_cache["catalog"] is None:
            _listing_cache["catalog"] = {}
        return _listing_cache["catalog"]
    catalog = catalog_from_listing(tools)
    _listing_cache.update(at=now, catalog=catalog)
    return catalog


async def _with_argument_shapes(definition: WorkflowDefinition, result: ValidationResponse) -> ValidationResponse:
    try:
        from app.services.workflow_engine.argument_shapes import check_argument_shapes

        catalog = await _activity_catalog()
        found = check_argument_shapes(definition.model_dump(mode="json"), catalog) or []
        seen = {(i.code, i.step_id, i.field) for i in result.issues}
        issues = list(result.issues)
        for raw in found:
            issue = raw if isinstance(raw, ValidationIssue) else ValidationIssue(**raw)
            key = (issue.code, issue.step_id, issue.field)
            if key not in seen:
                seen.add(key)
                issues.append(issue)
        return _finalise(issues)
    except Exception as exc:  # noqa: BLE001 - never blocks validation
        logger.debug("argument-shape check skipped: %s", exc)
        return result


def _plain(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}))


async def _inventory(client: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    from app.services import connector_service

    async def agents() -> Dict[str, Any]:
        items = await client.agents.list_async(page=0, page_size=200)
        return {(_plain(a)).get("id"): _plain(a) for a in items or []}

    async def connectors() -> Dict[str, Any]:
        listing = await connector_service.list_connectors()
        return {c["id"]: c for c in listing.get("items", [])}

    got = await asyncio.gather(agents() if client is not None else asyncio.sleep(0, {}), connectors(),
                               return_exceptions=True)
    agents_by_id = got[0] if isinstance(got[0], dict) else {}
    connectors_by_id = got[1] if isinstance(got[1], dict) else {}
    return agents_by_id, connectors_by_id


async def validate_with_rules(definition: WorkflowDefinition, client: Any = None,
                              record: bool = False) -> ValidationResponse:
    result = validate_workflow(definition)
    result = await _with_argument_shapes(definition, result)
    try:
        from app.rules import engine as rules_engine
        from app.rules import store as rules_store

        if client is None:
            try:
                from app.dependencies import get_ai_client

                client = get_ai_client()
            except Exception:  # noqa: BLE001
                client = None
        agents_by_id, connectors_by_id = await _inventory(client)
        refs = [r.rule_id for r in definition.rules or []]
        rules = await asyncio.to_thread(rules_store.effective_rules, "workflow", refs, definition.name)
        rule_issues = rules_engine.check_workflow(definition, agents_by_id, connectors_by_id, rules) or []
        if record:
            from app.rules import runtime as rules_runtime

            outcomes = rules_engine.workflow_validation_outcomes(rules, rule_issues)
            rules_runtime.record(outcomes, scope="workflow", subject_id=definition.name)
        if rule_issues:
            return _finalise(list(result.issues) + list(rule_issues))
    except Exception as exc:  # noqa: BLE001 - the structural result stands
        logger.warning("Workflow rules could not be checked for %s: %s", definition.name, exc)
    return result
