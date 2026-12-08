"""The credential check inside the code pipeline (R4b).

Every secret name a specification will read is settled before code is generated. One
``CodeCheck`` is shared by all the needs of a build, so each name is asked about once;
its lock makes concurrent needs ask one at a time.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, Iterable, List, Tuple

from app.build_prereqs import ask, resolve
from app.build_prereqs.models import METADATA_KEY, PrereqItem

logger = logging.getLogger(__name__)

_ENDPOINT_SUFFIXES = ("_URL", "_ENDPOINT", "_HOST", "_BASE", "_URI")
_CONFIG_SUFFIXES = ("_ID", "_REGION", "_TENANT", "_ACCOUNT", "_PROJECT", "_ORG", "_DOMAIN", "_SENDER", "_FROM")


def _settings() -> Any:
    from app.config import settings

    return settings


def _credential_kind(name: str) -> str:
    if "PASSWORD" in name or name.endswith("_PASS") or name.endswith("_PWD"):
        return "password"
    if "CLIENT_SECRET" in name:
        return "client_secret"
    if "DSN" in name or "CONNECTION" in name:
        return "connection_string"
    if "TOKEN" in name:
        return "token"
    return "api_key"


def item_for_name(name: str, why: str = "") -> PrereqItem:
    from app.vault import store as vault

    name = (name or "").strip().upper()
    if name.endswith(_ENDPOINT_SUFFIXES) or "_URL_" in name:
        category, kind = "endpoint", "url"
    elif name.endswith("_CLIENT_ID"):
        category, kind = "configuration", "client_id"
    elif name.endswith(_CONFIG_SUFFIXES):
        category, kind = "configuration", "config"
    else:
        category, kind = "credential", _credential_kind(name)
    words = [w for w in re.split(r"_+", name) if w]
    service = words[0].title() if words else ""
    label = " ".join(w if len(w) <= 3 and w.isupper() and w in ("API", "URL", "ID", "DSN") else w.lower()
                     for w in words)
    label = (label[:1].upper() + label[1:]) if label else name
    return PrereqItem(key=name, category=category, label=label, service=service, why=why, name=name,
                      secret_kind=kind, sensitive=bool(vault.KINDS.get(kind, {}).get("sensitive", True)))


class CodeCheck:
    def __init__(self, ctx: Any):
        self.ctx = ctx
        self._lock = asyncio.Lock()
        self._settled: Dict[str, PrereqItem] = {}
        record = (getattr(ctx, "metadata", None) or {}).get(METADATA_KEY) or {}
        for raw in record.get("items") or []:
            item = raw if isinstance(raw, PrereqItem) else PrereqItem.from_dict(raw)
            if item.settled and item.in_vault and item.name:
                self._settled[item.name] = item

    @property
    def can_ask(self) -> bool:
        return ask.can_ask(self.ctx)

    def settled(self, name: str) -> bool:
        return name in self._settled

    async def settle(self, names: Iterable[str], subject: str, why: str = "") -> Tuple[str, List[PrereqItem]]:
        settings = _settings()
        async with self._lock:
            wanted = [n for n in dict.fromkeys(str(n).strip() for n in names or []) if n]
            todo = [n for n in wanted if n not in self._settled]
            if not todo:
                return "continue", [self._settled[n] for n in wanted if n in self._settled]
            items = [item_for_name(n, why) for n in todo]
            spec_names = {id(i): n for i, n in zip(items, todo)}
            if getattr(settings, "VAULT_ENABLED", True):
                await resolve.attach_candidates(items)
            await resolve.auto_resolve(items, use_vault=bool(getattr(settings, "PREREQ_AUTO_USE_VAULT", True)),
                                       env_fallback=bool(getattr(settings, "VAULT_ENV_FALLBACK", True)))
            pending = [i for i in items if not i.settled]
            asked = False
            choice = "continue"
            if pending:
                if self.can_ask:
                    asked = True
                    title = (f"'{subject}' needs {len(pending)} credential(s) the first check did not find")
                    choice = await ask.settle_interactively(self.ctx, items, "code", title, subject)
                elif str(getattr(settings, "PREREQ_UNATTENDED_POLICY", "proceed")).lower() == "stop":
                    choice = "stop"
                else:
                    resolve.settle_unattended(items)
            if choice == "continue":
                for i in items:
                    # stored under the name the spec used: a vault pick may have renamed it
                    self._settled[spec_names[id(i)]] = i
            self._remember(subject, asked, items)
            return choice, items

    def _remember(self, subject: str, asked: bool, items: List[PrereqItem]) -> None:
        record = self.ctx.metadata.setdefault(METADATA_KEY, {"items": [], "stage": "code"})
        existing = record.setdefault("items", [])
        keys = {(x.get("key") if isinstance(x, dict) else x.key) for x in existing}
        for i in items:
            if i.key not in keys:
                existing.append(i.as_dict())
        self.ctx.emit("code_prerequisites", {"stage": "code", "subject": subject, "asked": asked,
                                             "items": [i.public() for i in items]})
