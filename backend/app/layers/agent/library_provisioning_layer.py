"""``LibraryProvisioningLayer``: creates and attaches an empty document library when
``LibrarySelectionLayer`` requested one because nothing in the inventory covered the
subject. No LLM call.

An empty library is deliberate: an unrelated one misgrounds the agent, and none leaves
instructions that cite sources the agent does not have. It runs before the guardrail
layer, so the envelope sees the libraries the agent will actually hold. Non-fatal: on
failure the agent is created without that grounding.
"""
from __future__ import annotations

import logging
from typing import Any

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn

logger = logging.getLogger(__name__)


class LibraryProvisioningLayer(Layer):
    name = "library_provisioning"
    label = "Provision documents"
    detail = "Create an empty library for a subject no existing library covers."

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and not ctx.agent_id and not ctx.conversation_id \
            and bool(getattr(ctx.agent_spec, "requested_library", None))

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.layers.agent.inventory_layer import INVENTORY_KEY
        from app.services import library_service

        spec = ctx.agent_spec
        req = spec.requested_library or {}
        name = str(req.get("name") or "").strip()
        if not name:
            return await next(ctx)
        description = str(req.get("description") or "")
        ctx.emit("status", {"message": f"Creating document library “{name}”…"})
        try:
            lib = await library_service.create_library(name, description)
        except Exception as exc:  # noqa: BLE001
            logger.warning("library %s not created: %s", name, exc)
            ctx.emit("library_provisioned", {"created": False, "name": name, "error": str(exc)[:300]})
            return await next(ctx)
        lib_id = (lib or {}).get("id")
        if not lib_id:
            return await next(ctx)
        spec.document_library_ids = list(spec.document_library_ids or []) + [lib_id]
        inv = ctx.metadata.get(INVENTORY_KEY)
        if isinstance(inv, dict):
            inv.setdefault("library_ids", []).append(lib_id)
            inv.setdefault("library_names", {})[lib_id] = name
        ctx.metadata.setdefault("created_library_ids", []).append(lib_id)
        spec.rationale = {**(spec.rationale or {}),
                          "library_provisioning": f"No existing library covered this subject, so “{name}” was created "
                                                  f"empty and attached. Add documents to it and the agent will use "
                                                  f"them."}
        ctx.emit("library_provisioned", {"created": True, "library_id": lib_id, "name": name,
                                         "description": description, "empty": True})
        return await next(ctx)
