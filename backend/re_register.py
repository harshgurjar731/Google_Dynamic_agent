"""Developer script: re-register every compiled workflow module.

For each ``workflow_<name>.py`` in ``GENERATED_WORKFLOWS_DIR`` it upserts the
``workflow_registry`` row through ``providers.temporal.registry.register()`` (version
+1, ``module_sha256`` of the file, task queue of the owning workspace). No API call,
so no session cookie is needed. Run from ``backend/``: ``python re_register.py``.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    from app.auth import workers
    from app.auth.context import unscoped
    from app.db_setup import prepare_database
    from app.providers.temporal import registry

    prepare_database(seed_rules=False)
    directory = workers.workflows_dir()
    if not directory.is_dir():
        print(f"No workflows folder at {directory}")
        return 1
    failures = 0
    with unscoped():
        for ws, files in workers.files_by_workspace(directory).items():
            for fname in files:
                name = fname[len("workflow_"):-3]
                sha = hashlib.sha256((directory / fname).read_bytes()).hexdigest()
                try:
                    rec = registry.register(ws, name, task_queue=workers.deployment_name(ws), module_sha256=sha)
                    print(f"OK   {name:<50} v{rec['version']} queue={rec['task_queue']}")
                except Exception as exc:  # noqa: BLE001 - report and continue
                    failures += 1
                    print(f"FAIL {name:<50} {str(exc)[:80]}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
