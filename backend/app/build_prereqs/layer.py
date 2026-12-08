"""``BuildPrerequisitesLayer``: settles what a workflow, agent or standalone tool build
needs from its user before anything is built, and stops the build when the user cancels
or the unattended policy says to stop.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from app.build_prereqs import analysis, apply, ask, resolve
from app.build_prereqs.models import METADATA_KEY, PrereqItem
from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn

logger = logging.getLogger(__name__)

STOPPED_KEY = "prerequisites_stopped"
_SUBJECTS = {"workflow": "this workflow", "agent": "this agent", "tool": "this tool"}
_PARTS = (("vault", "from the vault"), ("environment", "from the environment"), ("connector", "through a connector"),
          ("code", "built as code"), ("database", "on a database connection"), ("answered", "answered"),
          ("skipped", "skipped"), ("deferred", "to add later"), ("pending", "unsettled"))


def _settings() -> Any:
    from app.config import settings

    return settings


def _workflow_ready(ctx: PipelineContext) -> bool:
    return ctx.error is None and ctx.workflow_spec is not None


class BuildPrerequisitesLayer(Layer):
    label = "Check what the build needs from you"
    detail = "Credentials, service URLs, settings, integrations and databases, settled before anything is built."

    def __init__(self, stage: str = "workflow"):
        if stage not in _SUBJECTS:
            raise ValueError(f"Unknown prerequisites stage: {stage}")
        self.stage = stage
        self.name = f"{stage}_prerequisites"

    # ------------------------------------------------------------------ gating
    def should_run(self, ctx: PipelineContext) -> bool:
        if not self.enabled:
            return False
        if self.stage == "workflow":
            return _workflow_ready(ctx)
        if self.stage == "agent":
            return not ctx.agent_id and not ctx.conversation_id
        return True

    def _asks_integrations(self) -> bool:
        return self.stage in ("workflow", "agent") and bool(getattr(_settings(), "PREREQ_ASK_INTEGRATIONS", True))

    def _subject(self, ctx: PipelineContext) -> str:
        if self.stage == "tool" and self._purpose(ctx) == "activity":
            return "this activity"
        return _SUBJECTS[self.stage]

    def _prompt(self, ctx: PipelineContext) -> Tuple[str, List[str], str]:
        if self.stage == "workflow":
            caps = list(getattr(ctx.workflow_spec, "capabilities", None) or [])
            goal = getattr(ctx.workflow_spec, "goal", None) or ctx.query
            return analysis.workflow_user_prompt(goal, caps), [c.id for c in caps if getattr(c, "id", None)], \
                self._subject(ctx)
        if self.stage == "agent":
            req = ctx.requirements.as_prompt_block() if ctx.requirements is not None else ""
            return analysis.agent_user_prompt(ctx.query, req), [], self._subject(ctx)
        return analysis.tool_user_prompt(ctx.query, self._purpose(ctx)), [], self._subject(ctx)

    @staticmethod
    def _purpose(ctx: PipelineContext) -> str:
        return ctx.metadata.get("synthesis_purpose") or ctx.metadata.get("code_purpose") or "tool"

    def _step_connectors(self, ctx: PipelineContext) -> Dict[str, str]:
        if self.stage != "workflow":
            return {}
        return {c.id: c.connector_id for c in getattr(ctx.workflow_spec, "capabilities", None) or []
                if getattr(c, "kind", None) == "connector" and getattr(c, "connector_id", None)}

    # ------------------------------------------------------------------ run
    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        settings = _settings()
        if not getattr(settings, "PREREQ_CHECK_ENABLED", True):
            ctx.set_layer_summary(self.name, "Switched off in Settings → Vault.")
            return await next(ctx)
        ctx.emit("status", {"message": "Working out what this build needs from you…"})
        user, steps, subject = self._prompt(ctx)
        integrations = self._asks_integrations()
        connectors: List[Dict[str, Any]] = []
        if integrations:
            connectors = await resolve.list_connectors()
            user += analysis.integration_blocks(connectors)
        try:
            items, reasoning = await analysis.analyse(
                ctx.client, user, bool(getattr(settings, "PREREQ_ASK_FOR_INFORMATION", True)), steps,
                ask_integrations=integrations)
        except Exception as exc:  # noqa: BLE001 - never blocks the build
            logger.warning("prerequisite check failed: %s", exc)
            ctx.set_layer_summary(self.name, f"Check failed: {str(exc)[:200]}")
            return await next(ctx)

        if getattr(settings, "VAULT_ENABLED", True):
            await resolve.attach_candidates(items)
        await resolve.auto_resolve(items, use_vault=bool(getattr(settings, "PREREQ_AUTO_USE_VAULT", True))
                                   and bool(getattr(settings, "VAULT_ENABLED", True)),
                                   env_fallback=bool(getattr(settings, "VAULT_ENV_FALLBACK", True)))
        if integrations:
            await resolve.attach_integration_candidates(items, connectors)
            resolve.auto_resolve_integrations(items, step_connectors=self._step_connectors(ctx))

        pending = [i for i in items if not i.settled]
        want_ask = bool(pending) or (bool(items) and bool(getattr(settings, "PREREQ_ASK_WHEN_SATISFIED", False)))
        choice, asked = "continue", False
        if want_ask:
            cap = subject[:1].upper() + subject[1:]
            title = (f"{cap} needs {len(pending)} thing(s) from you before it is built" if pending
                     else f"Confirm what {subject} will use before it is built")
            policy = str(getattr(settings, "PREREQ_UNATTENDED_POLICY", "proceed")).lower()
            if ask.can_ask(ctx):
                asked = True
                choice = await ask.settle_interactively(ctx, items, self.stage, title, subject)
            elif policy == "stop" and any(i.category != "integration" for i in pending):
                choice = "stop"
            else:
                resolve.settle_unattended(items)
        resolve.cascade(items)
        self._record(ctx, items, reasoning, choice, asked)
        if choice in ("cancel", "stop"):
            return await self._stop(ctx, items, choice, next)

        if self.stage == "workflow" and integrations:
            try:
                changes = await apply.apply_to_workflow(ctx)
            except Exception as exc:  # noqa: BLE001
                logger.warning("applying prerequisite choices failed: %s", exc)
                changes = []
            if changes:
                ctx.emit("status", {"message": ("Plan changed to your choices: " + "; ".join(changes))[:400]})
        return await next(ctx)

    # ------------------------------------------------------------------ record and stop
    def _record(self, ctx: PipelineContext, items: List[PrereqItem], reasoning: str, choice: str,
                asked: bool) -> None:
        ctx.metadata[METADATA_KEY] = {"items": [i.as_dict() for i in items], "reasoning": reasoning,
                                      "choice": choice, "asked": asked, "stage": self.stage}
        if self.stage == "tool":
            # the synthesis runner hands these to the code pipeline
            from app.build_prereqs import guidance
            from app.build_prereqs.code_check import CodeCheck

            ctx.metadata[METADATA_KEY]["guidance"] = "\n".join(guidance.code_guidance(ctx)) or None
            if getattr(_settings(), "PREREQ_CODE_CHECK", True):
                ctx.metadata["code_check"] = CodeCheck(ctx)
        counts: Dict[str, int] = {}
        for i in items:
            counts[i.status] = counts.get(i.status, 0) + 1
        ctx.emit("prerequisites", {"stage": self.stage, "choice": choice, "asked": asked, "reasoning": reasoning,
                                   "counts": counts, "items": [i.public() for i in items]})
        needed = [i for i in items if i.needed]
        if not needed:
            ctx.set_layer_summary(self.name, "Nothing needed from you.")
            return
        parts = []
        for status, words in _PARTS:
            n = sum(1 for i in needed if i.status == status)
            if n:
                parts.append(f"{n} {words}")
        ctx.set_layer_summary(self.name, f"{len(needed)} prerequisite(s): " + ", ".join(parts))

    async def _stop(self, ctx: PipelineContext, items: List[PrereqItem], choice: str,
                    next: NextFn) -> PipelineContext:  # noqa: A002
        if choice == "cancel":
            message = "Stopped before building, at your request — nothing was created."
        else:
            missing = ", ".join(i.label or i.name or i.key for i in items if i.needed and not i.settled)
            message = (f"Not built: it needs {missing or 'prerequisites'} and nobody could be asked. Add them to the "
                       f"vault (Settings → Vault) and start again, or set 'When nobody can be asked' to proceed.")
        ctx.metadata[STOPPED_KEY] = True
        ctx.set_layer_summary(self.name, message)
        if self.stage == "workflow":
            ctx.emit("fatal_error", {"error": message, "reason": f"prerequisites_{choice}",
                                     "prerequisites": [i.public() for i in items]})
            ctx.error = message  # not set_error: the fatal_error event already announced it
            return await next(ctx)
        if self.stage == "agent":
            ctx.set_error(message)
            return ctx  # the agent layers do not check ctx.error, so end the chain here
        return ctx
