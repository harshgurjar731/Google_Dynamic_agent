"""Who is making the current request and which workspace it is scoped to.

Set by the auth middleware (and by boot provisioning / the worker) and inherited
by every asyncio task and ``to_thread`` call the request starts. Temporal runs
activities on threads that do not inherit context variables, so a per-workspace
worker also sets a process-wide workspace with ``set_process_workspace``.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Iterator, Optional


@dataclass(frozen=True)
class Principal:
    kind: str  # "user" | "admin"
    id: str
    email: str
    name: str = ""
    session_id: Optional[str] = None
    workspace_id: Optional[str] = None
    workspace_name: Optional[str] = None
    role_id: Optional[str] = None
    role_name: Optional[str] = None
    permissions: frozenset = field(default_factory=frozenset)
    must_change_password: bool = False

    @property
    def is_admin(self) -> bool:
        return self.kind == "admin"

    def can(self, perm: str) -> bool:
        return self.is_admin or perm in self.permissions

    @property
    def actor(self) -> str:
        return f"{self.kind}:{self.email}"


_principal: ContextVar[Optional[Principal]] = ContextVar("mdat_principal", default=None)
_workspace: ContextVar[Optional[str]] = ContextVar("mdat_workspace", default=None)
_unscoped: ContextVar[bool] = ContextVar("mdat_unscoped", default=False)

_process_workspace: Optional[str] = None


def current_principal() -> Optional[Principal]:
    return _principal.get()


def current_workspace_id() -> Optional[str]:
    """None when unscoped; else the request workspace; else the process workspace."""
    if _unscoped.get():
        return None
    ws = _workspace.get()
    if ws:
        return ws
    return _process_workspace


def current_actor(default: str = "system") -> str:
    p = _principal.get()
    return p.actor if p is not None else default


def set_process_workspace(ws: Optional[str]) -> None:
    """Process-wide default workspace for a per-workspace workflow worker."""
    global _process_workspace
    _process_workspace = ws or None


@contextmanager
def use_principal(p: Optional[Principal]) -> Iterator[Optional[Principal]]:
    t1 = _principal.set(p)
    t2 = _workspace.set(p.workspace_id if p is not None else None)
    try:
        yield p
    finally:
        _workspace.reset(t2)
        _principal.reset(t1)


@contextmanager
def use_workspace(ws: Optional[str]) -> Iterator[Optional[str]]:
    """For boot provisioning and tests."""
    t = _workspace.set(ws)
    try:
        yield ws
    finally:
        _workspace.reset(t)


@contextmanager
def unscoped() -> Iterator[None]:
    """See every workspace's rows (auth store and admin maintenance only)."""
    t = _unscoped.set(True)
    try:
        yield
    finally:
        _unscoped.reset(t)
