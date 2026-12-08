"""Developer script: recompile every stored workflow definition into its
``workflow_<name>.py`` module in ``GENERATED_WORKFLOWS_DIR``, without the API.

Run it from ``backend/`` (the folder is resolved against the current directory).
It neither registers nor deploys anything, and it bypasses the API's workspace
scope: it sees whatever ``list_workflows`` returns without a workspace context.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, os.getcwd())


def main() -> None:
    from app.config import settings
    from app.services.temporal_workflows_compiler import compile_workflow_to_python
    from app.services.workflow_engine.engine import get_workflow, list_workflows

    out_dir = Path(os.getcwd()) / settings.GENERATED_WORKFLOWS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    workflows = list_workflows()
    for item in workflows:
        name = item if isinstance(item, str) else getattr(item, "name", None) or (item.get("name") if isinstance(item, dict) else None)
        if not name:
            continue
        try:
            wf = get_workflow(name)
            code = compile_workflow_to_python(wf)
            (out_dir / f"workflow_{name}.py").write_text(code, encoding="utf-8")
            print(f"compiled {name}")
        except Exception as exc:  # noqa: BLE001 - report and continue
            print(f"FAILED {name}: {exc}")


if __name__ == "__main__":
    main()
