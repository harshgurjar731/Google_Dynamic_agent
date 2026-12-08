"""Build prerequisite items and their vocabulary.

A prerequisite is something a generated workflow needs before it can run: a
credential, endpoint, configuration value, piece of information, an external
integration or one of the user's databases.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Dict, Iterable, List, Optional

CATEGORIES = ("credential", "endpoint", "configuration", "information", "integration", "database")
VAULT_CATEGORIES = ("credential", "endpoint", "configuration")
STATUSES = (
    "pending",
    "vault",
    "environment",
    "answered",
    "skipped",
    "deferred",
    "connector",
    "code",
    "database",
    "not_needed",
)
SETTLED_STATUSES = frozenset(s for s in STATUSES if s != "pending")
METADATA_KEY = "build_prerequisites"


@dataclass
class PrereqItem:
    key: str
    category: str = "credential"
    label: str = ""
    service: str = ""
    why: str = ""
    name: str = ""  # UPPER_SNAKE_CASE
    secret_kind: str = ""
    sensitive: bool = True
    required: bool = True
    format_hint: str = ""
    alternative: str = ""
    default: str = ""
    used_by: List[str] = field(default_factory=list)
    candidates: List[Dict[str, Any]] = field(default_factory=list)
    status: str = "pending"
    auto: bool = False
    secret_id: Optional[str] = None
    secret_name: Optional[str] = None
    value: Optional[str] = None  # only ever set for information items
    instruction: str = ""
    # integration links
    integration: str = ""
    connectors: List[Dict[str, Any]] = field(default_factory=list)
    operations: List[str] = field(default_factory=list)
    connector_id: str = ""
    connector_name: str = ""
    # database items
    engine: str = ""
    tables: List[str] = field(default_factory=list)
    access: str = "read_only"
    connections: List[Dict[str, Any]] = field(default_factory=list)
    connection_id: str = ""
    connection_name: str = ""

    @property
    def in_vault(self) -> bool:
        return self.category in VAULT_CATEGORIES

    @property
    def settled(self) -> bool:
        return self.status in SETTLED_STATUSES

    @property
    def needed(self) -> bool:
        return self.status != "not_needed"

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def public(self) -> Dict[str, Any]:
        """Safe for the browser: never includes the value of a vault-category item."""
        d = self.as_dict()
        if self.in_vault:
            d["value"] = None
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PrereqItem":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


def summary(items: Iterable[PrereqItem]) -> Dict[str, int]:
    counts = Counter(i.status for i in items)
    return {s: counts.get(s, 0) for s in STATUSES if counts.get(s)}
