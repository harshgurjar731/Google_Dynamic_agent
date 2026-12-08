"""Create and migrate every table the backend uses (idempotent).

Shared by the API server (``main.lifespan``, with ``seed_rules=False``) and the
Temporal workflow worker (default ``seed_rules=True``; a deployed worker starts on
a brand-new database). Only the rules seed is guarded: a failing migration raises
and aborts start-up on purpose, because later code reads those columns.

Adding a new models module requires adding its import here, otherwise
``create_all`` will not create its table on a fresh database.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def _import_models() -> None:
    # Imported for their side effects: each registers its tables with Base.
    import app.auth.models  # noqa: F401
    import app.catalog.models  # noqa: F401
    import app.db_connections.models  # noqa: F401
    import app.knowledge.models  # noqa: F401
    import app.learning  # noqa: F401  (build_lessons)
    import app.process.models  # noqa: F401
    import app.rag.models  # noqa: F401
    import app.remote_server_model  # noqa: F401
    import app.rules.models  # noqa: F401
    import app.runs.models  # noqa: F401
    import app.safety.models  # noqa: F401
    import app.services.workflow_engine.reviews  # noqa: F401
    import app.services.workflow_engine.run_history  # noqa: F401
    import app.vault.models  # noqa: F401
    import app.workflow_inputs.models  # noqa: F401
    import app.workflow_revisions.models  # noqa: F401


def prepare_database(*, seed_rules: bool = True) -> None:
    from app.auth.setup import prepare_auth
    from app.database import create_tables
    from app.knowledge import reference as knowledge_reference
    from app.process import templates as process_templates
    from app.providers.schema import ensure_provider_schema
    from app.rag import schema as rag_schema
    from app.remote_servers import schema as remote_servers_schema
    from app.rules import schema as rules_schema
    from app.safety import store as safety_store
    from app.vault import store as vault_store
    from app.workflow_revisions import models as revision_models

    _import_models()
    create_tables()
    # prepare_auth adds the workspace_id columns every store filters on, so it runs
    # before any other ensure_schema, seed or read.
    prepare_auth()

    rules_schema.ensure_schema()
    remote_servers_schema.ensure_schema()
    revision_models.ensure_schema()
    knowledge_reference.ensure_schema()
    rag_schema.ensure_schema()

    process_templates.ensure_schema()
    process_templates.ensure_builtin()

    # Provider tables (agents, conversations, libraries, connectors, registry):
    # after the additive schemas, before the seeds and the system-agent provisioning.
    ensure_provider_schema()

    safety_store.seed()
    vault_store.purge_audit()

    if seed_rules:
        try:
            from app.rules import seed as rules_seed

            rules_seed.load_seed()
        except Exception as exc:
            logger.warning("Could not seed the recommended rules: %s", exc)
