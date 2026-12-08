"""What can be granted, the built-in roles, and the deny-by-default route policy.

Every ``/api`` route needs a matching rule (first match wins) or it is denied. The
browser receives the same rules (``export_rules``) and evaluates them in JavaScript,
so patterns use only regex syntax that ``RegExp`` reads the same way. Platform
administration (workspaces, users, roles, Settings writes, the vault master key,
cleanup) is not a permission: only admins can do it.

Order matters: ``/workflows/executions`` before ``/workflows/<name>``, the specific
settings rules before the ``/settings`` catch-all, ontology tagging before the
catalog catch-all, databases before the vault rules.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Optional, Pattern, Tuple


@dataclass(frozen=True)
class Permission:
    key: str
    group: str
    label: str
    description: str
    shared: bool = False


PERMISSIONS: List[Permission] = [
    Permission("orchestrator.use", "Build", "Use the orchestrator",
               "Ask the orchestrator to build agents, tools and workflows."),
    Permission("chat.use", "Build", "Chat with agents", "Chat with agents and upload files to a chat."),
    Permission("agents.view", "Agents", "View agents", "See agents and their configuration."),
    Permission("agents.manage", "Agents", "Manage agents", "Create, change, evaluate and delete agents."),
    Permission("tools.view", "Tools", "View tools", "See tools, their versions and test results."),
    Permission("tools.manage", "Tools", "Manage tools", "Synthesise, approve, activate, test and delete tools."),
    Permission("workflows.view", "Workflows", "View workflows", "See workflows, their executions and metrics."),
    Permission("workflows.run", "Workflows", "Run workflows", "Start, signal, cancel and reset executions."),
    Permission("workflows.manage", "Workflows", "Manage workflows",
               "Plan, create, change, revise and delete workflows."),
    Permission("workflows.deploy", "Workflows", "Deploy workflows",
               "Publish and register workflows and build deployment packages."),
    Permission("connectors.view", "Connectors", "View connectors", "See connectors and MCP servers."),
    Permission("connectors.manage", "Connectors", "Manage connectors",
               "Add, authenticate, activate and remove connectors and MCP servers."),
    Permission("remote_servers.view", "Remote servers", "View remote servers",
               "See remote servers, their checks and deployments."),
    Permission("remote_servers.manage", "Remote servers", "Manage remote servers",
               "Add servers, run commands and deploy workflows to them."),
    Permission("knowledge.view", "Knowledge", "View knowledge", "See libraries, documents, knowledge and graphs."),
    Permission("knowledge.manage", "Knowledge", "Manage knowledge",
               "Upload documents and change libraries and knowledge."),
    Permission("catalog.view", "Catalog", "View the catalog", "See the ontology, processes and templates.",
               shared=True),
    Permission("catalog.manage", "Catalog", "Manage the catalog", "Change the ontology, processes and templates.",
               shared=True),
    Permission("rules.view", "Rules", "View rules", "See rules and their activity.", shared=True),
    Permission("rules.manage", "Rules", "Manage rules", "Create, change and assign rules.", shared=True),
    Permission("reviews.view", "Reviews", "View reviews", "See human reviews."),
    Permission("reviews.decide", "Reviews", "Decide reviews", "Approve, edit or reject human reviews."),
    Permission("logs.view", "Logs", "View logs", "See traces and activity logs."),
    Permission("vault.view", "Vault", "View the vault", "See which vault entries exist (never their values)."),
    Permission("vault.manage", "Vault", "Manage the vault", "Create entries and set their values."),
    Permission("vault.reveal", "Vault", "Reveal vault values", "Show sensitive values when revealing is on."),
    Permission("settings.view", "Settings", "View settings", "See the platform settings.", shared=True),
]
PERMISSION_KEYS: Tuple[str, ...] = tuple(p.key for p in PERMISSIONS)
BY_KEY: Dict[str, Permission] = {p.key: p for p in PERMISSIONS}

_VIEWS = tuple(k for k in PERMISSION_KEYS if k.endswith(".view"))


@dataclass(frozen=True)
class SystemRole:
    key: str
    name: str
    description: str
    permissions: Tuple[str, ...]


SYSTEM_ROLES: List[SystemRole] = [
    SystemRole("maintainer", "Maintainer", "Everything in the workspace.", PERMISSION_KEYS),
    SystemRole("builder", "Builder", "Builds agents, tools, workflows, connectors and knowledge.",
               _VIEWS + ("orchestrator.use", "chat.use", "agents.manage", "tools.manage", "workflows.run",
                         "workflows.manage", "connectors.manage", "knowledge.manage", "vault.manage")),
    SystemRole("operator", "Operator", "Runs workflows and chats with agents.", _VIEWS + ("chat.use", "workflows.run")),
    SystemRole("reviewer", "Reviewer", "Decides human reviews.", _VIEWS + ("reviews.decide",)),
    SystemRole("viewer", "Viewer", "Sees everything, changes nothing.", _VIEWS),
]


def clean_permissions(values: Optional[Iterable[str]]) -> List[str]:
    return sorted({v for v in (values or []) if v in BY_KEY})


# --------------------------------------------------------------------------- access levels
PUBLIC = "public"   # no session
USER = "user"       # any signed-in user
ANY = "any"         # any signed-in user or admin
ADMIN = "admin"     # a platform admin
SELF = "self"       # the caller's own session
PERM = "perm"

_ALL_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
_WRITE = "POST|PUT|PATCH|DELETE"


@dataclass(frozen=True)
class Rule:
    methods: FrozenSet[str]
    pattern: str
    access: str
    perms: Tuple[str, ...] = ()
    admin_ok: bool = False
    regex: Pattern = field(default=None, compare=False, repr=False)

    def matches(self, method: str, path: str) -> bool:
        return method.upper() in self.methods and bool(self.regex.match(path))


def _r(methods: str, pattern: str, access: str = PERM, *perms: str, admin_ok: bool = False) -> Rule:
    ms = _ALL_METHODS if methods == "*" else frozenset(m.strip().upper() for m in methods.split("|"))
    return Rule(ms, pattern, access, tuple(perms), admin_ok, re.compile("^" + pattern + "$"))


_CHAT = ("chat.use", "orchestrator.use")
_TAGGERS = ("agents.manage", "tools.manage", "workflows.manage", "catalog.manage")

RULES: List[Rule] = [
    # ---- auth and admin
    _r("*", r"/auth/.*", SELF),
    _r("POST", r"/admin/auth/login", PUBLIC),
    _r("*", r"/admin/.*", ADMIN),
    # ---- internal routes (validated by their own one-time state / token)
    _r("GET", r"/connectors/oauth/callback", PUBLIC),
    _r("*", r"/internal/.*", PUBLIC),
    # ---- settings
    _r("GET", r"/settings/public", PUBLIC),
    _r("GET", r"/settings/models/catalog", ANY),
    _r("GET", r"/settings", PERM, "settings.view", admin_ok=True),
    _r("*", r"/settings(/.*)?", ADMIN),
    # ---- status and progress
    _r("GET", r"/status", ANY),
    _r("GET", r"/ops/[^/]+/events", ANY),
    # ---- orchestrator, chat, conversations, uploads
    _r("POST", r"/orchestrate(/stream)?", PERM, "orchestrator.use", "chat.use"),
    _r("POST", r"/chat/(completions|stream)", PERM, *_CHAT),
    _r("GET|DELETE", r"/conversations(/.*)?", PERM, *_CHAT),
    _r("GET|POST", r"/uploads/(image|file|support)(/.*)?", PERM, *_CHAT),
    # ---- runs
    _r("POST", r"/runs/agent-evaluate", PERM, "agents.manage"),
    _r("POST", r"/runs/agent", PERM, "orchestrator.use"),
    _r("POST", r"/runs/(workflow-plan|workflow-refine|workflow-verify)", PERM, "workflows.manage"),
    _r("POST", r"/runs/rebuild", PERM, "workflows.manage", "tools.manage"),
    _r("POST", r"/runs/synthesis", PERM, "tools.manage"),
    _r("GET", r"/runs(/.*)?", USER),
    _r("POST", r"/runs/[^/]+/(cancel|decisions/.*)", USER),
    # ---- agents, tools, mcp, connectors
    _r("GET", r"/agents(/.*)?", PERM, "agents.view"),
    _r(_WRITE, r"/agents(/.*)?", PERM, "agents.manage"),
    _r("GET", r"/tools(/.*)?", PERM, "tools.view"),
    _r(_WRITE, r"/tools(/.*)?", PERM, "tools.manage"),
    _r("GET", r"/mcp(/.*)?", PERM, "connectors.view"),
    _r(_WRITE, r"/mcp(/.*)?", PERM, "connectors.manage"),
    _r("GET", r"/connectors(/.*)?", PERM, "connectors.view"),
    _r(_WRITE, r"/connectors(/.*)?", PERM, "connectors.manage"),
    # ---- workflows: executions first
    _r("GET", r"/workflows/executions(/.*)?", PERM, "workflows.view"),
    _r("POST", r"/workflows/executions(/.*)?", PERM, "workflows.run"),
    _r("POST", r"/workflows/[^/]+/(execute|inputs/.*)", PERM, "workflows.run"),
    _r("*", r"/workflows/[^/]+/(publish|register|export)", PERM, "workflows.deploy"),
    _r("*", r"/workflows/[^/]+/deployment/.*", PERM, "workflows.deploy"),
    _r("GET", r"/workflows(/.*)?", PERM, "workflows.view"),
    _r(_WRITE, r"/workflows(/.*)?", PERM, "workflows.manage"),
    # ---- ontology (tagging before the catalog catch-all)
    _r(_WRITE, r"/ontology/(annotations|classify)(/.*)?", PERM, *_TAGGERS),
    _r("GET", r"/ontology(/.*)?", PERM, "catalog.view"),
    _r(_WRITE, r"/ontology(/.*)?", PERM, "catalog.manage"),
    # ---- processes
    _r("*", r"/processes/recommendations(/.*)?", PERM, "knowledge.manage"),
    _r("POST", r"/processes/(validate|templates/preview)", PERM, "catalog.view"),
    _r("GET", r"/processes(/.*)?", PERM, "catalog.view"),
    _r(_WRITE, r"/processes(/.*)?", PERM, "catalog.manage"),
    # ---- knowledge, industry knowledge, rag, libraries
    _r("POST", r"/knowledge/retrieve", PERM, "knowledge.view"),
    _r("GET", r"/knowledge(/.*)?", PERM, "knowledge.view"),
    _r(_WRITE, r"/knowledge(/.*)?", PERM, "knowledge.manage"),
    _r("POST", r"/industry-knowledge/preview", PERM, "knowledge.view"),
    _r("GET", r"/industry-knowledge(/.*)?", PERM, "knowledge.view"),
    _r(_WRITE, r"/industry-knowledge(/.*)?", PERM, "knowledge.manage"),
    _r("POST", r"/rag/(search|graph/query|optimizer/preview|retrieve)", PERM, "knowledge.view"),
    _r("GET", r"/rag(/.*)?", PERM, "knowledge.view"),
    _r(_WRITE, r"/rag(/.*)?", PERM, "knowledge.manage"),
    _r("GET", r"/libraries(/.*)?", PERM, "knowledge.view"),
    _r(_WRITE, r"/libraries(/.*)?", PERM, "knowledge.manage"),
    # ---- rules and safety rules
    _r("PUT", r"/rules/agents/[^/]+", PERM, "rules.manage", "agents.manage"),
    _r("POST", r"/rules/suggest", PERM, "rules.manage", "agents.manage", "workflows.manage"),
    _r("GET", r"/rules(/.*)?", PERM, "rules.view"),
    _r(_WRITE, r"/rules(/.*)?", PERM, "rules.manage"),
    _r("GET", r"/safety-rules(/.*)?", PERM, "rules.view"),
    _r(_WRITE, r"/safety-rules(/.*)?", PERM, "rules.manage"),
    # ---- reviews and logs
    _r("GET", r"/reviews(/.*)?", PERM, "reviews.view"),
    _r("POST", r"/reviews/[^/]+/decision", PERM, "reviews.decide"),
    _r("GET", r"/observability(/.*)?", PERM, "logs.view"),
    # ---- remote servers
    _r("GET", r"/remote-servers(/.*)?", PERM, "remote_servers.view"),
    _r(_WRITE, r"/remote-servers(/.*)?", PERM, "remote_servers.manage"),
    # ---- databases (before the vault: connection URLs live in the vault)
    _r("GET", r"/databases(/.*)?", PERM, "vault.view", "vault.manage", "workflows.manage", "tools.manage",
       "connectors.view"),
    _r("POST", r"/databases/test", PERM, "vault.manage", "workflows.manage", "tools.manage"),
    _r(_WRITE, r"/databases(/.*)?", PERM, "vault.manage"),
    # ---- vault
    _r("POST", r"/vault/(rotate-key|generate-key)", ADMIN),
    _r("*", r"/vault/secrets/[^/]+/reveal", PERM, "vault.reveal"),
    _r("GET", r"/vault(/.*)?", PERM, "vault.view", "vault.manage", "workflows.manage", "tools.manage"),
    _r(_WRITE, r"/vault(/.*)?", PERM, "vault.manage"),
]


def export_rules() -> List[Dict[str, object]]:
    return [{"methods": sorted(r.methods), "pattern": r.pattern, "access": r.access, "perms": list(r.perms),
             "admin_ok": r.admin_ok} for r in RULES]


def match(method: str, path: str) -> Optional[Rule]:
    """The first matching rule for a path without ``/api``; None means deny."""
    for rule in RULES:
        if rule.matches(method, path):
            return rule
    return None
