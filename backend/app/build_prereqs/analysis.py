"""The prerequisite decision: one completion lists only what a build needs from its user.

The model sees the vault catalogue (names, never values) and, when integrations are
asked, the connector and database catalogues (never a URL or password). The returned
items are validated and normalised by ``parse_items``.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.build_prereqs.models import CATEGORIES, VAULT_CATEGORIES, PrereqItem

logger = logging.getLogger(__name__)

MAX_ITEMS = 16

_INFORMATION_RULE = """- "information": a fact only the user knows and the build cannot work without (their company name, a
  threshold they must choose, the mailbox replies go to). Ask for it ONLY when a sensible default does not exist;
  give "default" whenever one does.
"""

_INTEGRATION_RULE = """- "integration": an external application the work uses through the user's OWN account — CRM,
  ticketing, chat, email, calendar, file storage, ERP, HR, code hosting, or an internal system with an MCP server.
  List ONE item per system, shared by every step that uses it ("used_by"), with "operations" (what the steps do
  with it) and "connector_match" (the id of the CONNECTOR CATALOGUE entry that serves it, or null). What CODE would
  need to call its API (key, base URL, account id) is listed as separate credential / endpoint / configuration
  items whose "integration" is this integration's key. Public data feeds are not integrations; databases are not
  integrations.
- "database": the user's OWN database the work reads or writes directly. Its key and name are UPPER_SNAKE and end in
  _DB (e.g. CLAIMS_DB); give "engine", "tables" (the tables it touches), "access" ("read_only" unless the work must
  change data) and "connection_match" (the name of the DATABASE CATALOGUE entry, or null). List no credential for a
  database: its connection holds it.
"""

_INTEGRATION_FIELDS = """,
   "operations": ["integration only: what the steps do with it"],
   "connector_match": "integration only: a CONNECTOR CATALOGUE id, or null",
   "engine": "database only: postgresql | mysql | sqlite | mssql | ...",
   "tables": ["database only: table names"],
   "access": "database only: read_only | read_write",
   "connection_match": "database only: a DATABASE CATALOGUE name, or null",
   "integration": "credential/endpoint/configuration only: the key of the integration it belongs to, or null\""""

_SYSTEM = """You decide what a build needs FROM ITS USER before it can be built and run. Most builds need nothing:
return an empty list unless an item is truly required.

Categories:
- "credential": a secret the code must send to an external API it calls (API key, token, password, client secret).
- "endpoint": the URL of a service that is specific to the user (their instance, tenant or self-hosted server).
- "configuration": a non-secret account setting the code needs (account id, region, tenant, sender address).
{information_rule}{integration_rule}
The platform already supplies — never list these: Gemini models and their access, RAG document libraries and the
knowledge graph, uploaded documents, the run's input data, the platform's own database, and connectors
(registered MCP servers handle their own sign-in). {connector_step_rule}

Prefer a credential-free alternative when one exists (a public dataset, an open API, the run input), and say so in
"alternative".

Names: "name" is UPPER_SNAKE_CASE (e.g. OPENWEATHER_API_KEY). If a VAULT CATALOGUE entry already fits, set
"vault_match" to its name and use that name.

Return JSON, at most {max_items} items:
{{"items": [
  {{"key": "short_snake_key",
   "category": "credential" | "endpoint" | "configuration"{information_category}{integration_category},
   "label": "what it is, for a person",
   "service": "the external service or system",
   "why": "which step needs it and for what",
   "name": "UPPER_SNAKE_NAME",
   "kind": "api_key | token | password | client_id | client_secret | url | connection_string | config | username",
   "required": true,
   "format_hint": "what a valid value looks like",
   "alternative": "how to do without it, or empty",
   "default": "information only: the value to assume if the user gives none",
   "vault_match": "a VAULT CATALOGUE name, or null",
   "used_by": ["step ids, empty for everywhere"]{integration_fields}}}
 ],
 "reasoning": "one or two sentences"}}"""

_CONNECTOR_STEP_RULE = "A step routed to a connector already has its access: list no credential for it."
_CONNECTOR_STEP_RULE_INTEGRATIONS = ("A step routed to a connector already has its access: list no credential for it "
                                     "(its integration is still listed, with connector_match set to that connector).")

_DEFAULT_KIND = {"credential": "api_key", "endpoint": "url", "configuration": "config"}
_FIELD_MAX = {"label": 120, "service": 80, "why": 400, "format_hint": 200, "alternative": 400, "default": 400}


def system_prompt(ask_information: bool, ask_integrations: bool = False) -> str:
    return _SYSTEM.format(
        information_rule=_INFORMATION_RULE if ask_information else "",
        integration_rule=_INTEGRATION_RULE if ask_integrations else "",
        information_category=' | "information"' if ask_information else "",
        integration_category=' | "integration" | "database"' if ask_integrations else "",
        integration_fields=_INTEGRATION_FIELDS if ask_integrations else "",
        connector_step_rule=_CONNECTOR_STEP_RULE_INTEGRATIONS if ask_integrations else _CONNECTOR_STEP_RULE,
        max_items=MAX_ITEMS,
    )


# --------------------------------------------------------------------------- catalogues
def _connector_block(connectors: Sequence[Dict[str, Any]]) -> str:
    rows = [{"id": c.get("id"), "name": c.get("title") or c.get("name") or "",
             "description": (c.get("description") or "")[:240], "authenticated": bool(c.get("is_authenticated"))}
            for c in connectors or [] if c.get("id")]
    if not rows:
        return "(none — no connector or MCP server is registered yet)"
    return json.dumps(rows, ensure_ascii=False)


def _database_block() -> str:
    try:
        from app.db_connections import store as db_store

        rows = db_store.catalogue()
    except Exception as exc:  # noqa: BLE001
        logger.debug("database catalogue unavailable: %s", exc)
        rows = []
    if not rows:
        return "(none — no database is connected yet)"
    return json.dumps(rows, ensure_ascii=False)


def integration_blocks(connectors: Sequence[Dict[str, Any]]) -> str:
    """Appended to the user prompt when integrations are asked. Never contains a URL or password."""
    return ("\n\nCONNECTOR CATALOGUE (connectors and registered MCP servers):\n" + _connector_block(connectors)
            + "\n\nDATABASE CATALOGUE:\n" + _database_block())


def _vault_block() -> str:
    from app.config import settings
    from app.vault import store as vault

    if not getattr(settings, "VAULT_ENABLED", True):
        return "The vault is switched off: nothing is stored."
    try:
        rows = vault.catalogue()
    except Exception as exc:  # noqa: BLE001
        logger.debug("vault catalogue unavailable: %s", exc)
        rows = []
    if not rows:
        return "(empty — nothing is stored in the vault yet)"
    return json.dumps(rows, ensure_ascii=False)


def _with_vault(body: str) -> str:
    return f"{body}\n\nVAULT CATALOGUE (names only):\n{_vault_block()}"


def workflow_user_prompt(goal: str, capabilities: Iterable[Any]) -> str:
    lines = []
    for c in capabilities or []:
        get = (lambda k, c=c: c.get(k)) if isinstance(c, dict) else (lambda k, c=c: getattr(c, k, None))
        lines.append(json.dumps({"id": get("id"), "name": get("name"), "purpose": get("purpose"),
                                 "runs_as": get("kind") or "agent", "inputs": get("inputs") or [],
                                 "outputs": get("outputs") or [], "connector": get("connector_id")},
                                ensure_ascii=False))
    steps = "\n".join(lines) or "(no steps)"
    return _with_vault(f"WORKFLOW GOAL:\n{goal}\n\nSTEPS:\n{steps}")


def tool_user_prompt(task: str, purpose: str = "tool") -> str:
    noun = "activity" if purpose == "activity" else "tool"
    return _with_vault(f"A new {noun} is to be built for this task:\n{task}")


def agent_user_prompt(query: str, requirement_block: str = "") -> str:
    body = f"An agent is to be built for this request:\n{query}"
    if requirement_block:
        body += f"\n\n{requirement_block}"
    return _with_vault(body)


# --------------------------------------------------------------------------- decision
async def analyse(client: Any, user: str, ask_information: bool, known_steps: Optional[Iterable[str]] = None,
                  ask_integrations: bool = False) -> Tuple[List[PrereqItem], str]:
    from app import llm_routes
    from app.core.decision import decide, parse_json

    raw = await decide(client, llm_routes.route_for("prerequisite_analysis"),
                       system_prompt(ask_information, ask_integrations), user, phase="prerequisite_analysis")
    data = parse_json(raw)
    if not isinstance(data, dict):
        raise ValueError("The prerequisite check did not return JSON.")
    items = parse_items(data.get("items") or [], ask_information, known_steps, ask_integrations)
    return items, str(data.get("reasoning") or "")[:600]


def _snake(text: Any) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", str(text or "").lower())).strip("_")


def _text(raw: Dict[str, Any], key: str) -> str:
    v = raw.get(key)
    return "" if v is None else str(v).strip()[:_FIELD_MAX.get(key, 200)]


def _vault_valid(name: str) -> bool:
    from app.vault import store as vault

    valid = getattr(vault, "valid_name", None)
    return bool(valid(name)) if callable(valid) else bool(vault.NAME_RE.match(name or ""))


def _database_name(raw: Dict[str, Any]) -> str:
    from app.db_connections import store as db_store

    match = raw.get("connection_match")
    if match:
        return db_store.normalise_name(match)
    base = db_store.normalise_name(raw.get("name") or raw.get("key") or raw.get("label") or "")
    if base and not base.endswith("_DB"):
        base = (base[: 40 - 3].rstrip("_") + "_DB")
    return base[:40]


def _strings(value: Any, limit: int, size: int) -> List[str]:
    if isinstance(value, str):
        value = [value]
    out = []
    for v in value or []:
        s = str(v or "").strip()[:size]
        if s and s not in out:
            out.append(s)
    return out[:limit]


def parse_items(raw: Any, ask_information: bool, known_steps: Optional[Iterable[str]] = None,
                ask_integrations: bool = False) -> List[PrereqItem]:
    from app.vault import store as vault

    known = set(known_steps or [])
    allowed = set(VAULT_CATEGORIES) | ({"information"} if ask_information else set())
    if ask_integrations:
        allowed |= {"integration", "database"}
    out: List[PrereqItem] = []
    by_key: Dict[str, PrereqItem] = {}
    for r in raw if isinstance(raw, list) else []:
        if not isinstance(r, dict):
            continue
        cat = str(r.get("category") or "").strip().lower()
        if cat not in CATEGORIES or cat not in allowed:
            continue
        used_by = [s for s in _strings(r.get("used_by"), 40, 80) if not known or s in known]
        item = PrereqItem(key="", category=cat, label=_text(r, "label"), service=_text(r, "service"),
                          why=_text(r, "why"), required=bool(r.get("required", True)),
                          format_hint=_text(r, "format_hint"), alternative=_text(r, "alternative"),
                          used_by=used_by)
        if cat == "integration":
            base = _snake(r.get("service") or r.get("key") or r.get("label"))
            base = re.sub(r"^integration_", "", base)
            if not base:
                continue
            item.key = f"integration_{base}"[:64]
            item.sensitive = False
            item.operations = _strings(r.get("operations"), 12, 400)
            item.connector_id = str(r.get("connector_match") or "").strip()
        elif cat == "database":
            from app.db_connections import engines as db_engines
            from app.db_connections import store as db_store

            name = _database_name(r)
            if not db_store.valid_name(name):
                continue
            item.key = item.name = name
            item.sensitive = False
            engine = str(r.get("engine") or "").strip().lower()
            item.engine = engine if engine in db_engines.ENGINES else ""
            item.tables = _strings(r.get("tables"), 30, 128)
            access = str(r.get("access") or "read_only").strip().lower()
            item.access = access if access in ("read_only", "read_write") else "read_only"
            item.connection_name = str(r.get("connection_match") or "").strip() and name
        elif cat in VAULT_CATEGORIES:
            name = vault.normalise_name(r.get("vault_match") or r.get("name") or r.get("key") or r.get("label"))
            if not _vault_valid(name):
                continue
            item.key = item.name = name
            kind = str(r.get("kind") or "").strip().lower()
            item.secret_kind = kind if kind in vault.KINDS else _DEFAULT_KIND[cat]
            item.sensitive = bool(vault.KINDS[item.secret_kind]["sensitive"])
            item.integration = _snake(r.get("integration"))
        else:  # information
            base = re.sub(r"^info_", "", _snake(r.get("key") or r.get("name") or r.get("label")))
            if not base:
                continue
            item.key = f"info_{base}"[:64]
            item.sensitive = False
            item.default = _text(r, "default")
        prior = by_key.get(item.key)
        if prior is not None:
            if prior.used_by and item.used_by:
                prior.used_by = list(dict.fromkeys(prior.used_by + item.used_by))
            continue
        by_key[item.key] = item
        out.append(item)
        if len(out) >= MAX_ITEMS:
            break
    integrations = {i.key: i for i in out if i.category == "integration"}
    for i in out:
        if not i.integration or i.integration in integrations:
            continue
        want = re.sub(r"^integration_", "", i.integration)
        svc = _snake(i.service)
        hit = next((k for k, it in integrations.items()
                    if k == f"integration_{want}" or (svc and _snake(it.service) == svc)), "")
        i.integration = hit
    return out
