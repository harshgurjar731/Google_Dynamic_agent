"""Prepare auth at start-up, idempotently.

Tables, the registration of scoped models, the built-in roles, the Default workspace
(``key_source=platform``: the VM's attached service account or
``GOOGLE_APPLICATION_CREDENTIALS``), the ``workspace_id`` migration, the first admin,
and purging expired sessions and links. It must run before any other store reads,
because the other stores filter on ``workspace_id``. Errors propagate and abort
start-up; only an unverifiable platform credential is tolerated (the Default
workspace is then recorded with ``key_status=unverified``).
"""
from __future__ import annotations

import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)


def register_scoped_models() -> None:
    from app.auth import scoping
    from app.db_connections.models import DatabaseConnection, DatabaseQuery
    from app.remote_server_model import RemoteDeployment, RemoteServer
    from app.runs.models import PipelineRunRecord
    from app.services.workflow_engine.engine import _DeletedWorkflowRecord, _WorkflowRecord
    from app.services.workflow_engine.reviews import HumanReview
    from app.services.workflow_engine.run_history import LocalExecution
    from app.vault.models import VaultAuditEvent, VaultSecret
    from app.workflow_revisions.models import WorkflowRevisionRecord, WorkflowVersionRecord

    scoping.register(_WorkflowRecord, _DeletedWorkflowRecord, WorkflowRevisionRecord, WorkflowVersionRecord,
                     PipelineRunRecord, HumanReview, VaultSecret, VaultAuditEvent, RemoteServer, RemoteDeployment,
                     LocalExecution, DatabaseConnection, DatabaseQuery)
    scoping.install()


def prepare_auth() -> Dict[str, Any]:
    import app.auth.models  # noqa: F401 - registers the auth tables
    from app.auth import scoping, store
    from app.database import create_tables

    create_tables()
    register_scoped_models()
    roles_updated = store.ensure_system_roles()
    default_ws = store.ensure_default_workspace()
    assigned = scoping.ensure_columns(default_ws)
    admin = store.ensure_bootstrap_admin()
    purged = store.purge_expired()
    summary = {"roles_updated": roles_updated, "default_workspace": default_ws,
               "rows_assigned": sum(assigned.values()), "bootstrap_admin": bool(admin), "purged": purged}
    logger.info("Auth prepared: %s", summary)
    return summary
