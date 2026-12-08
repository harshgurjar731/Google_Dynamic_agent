"""Build prerequisites: what a build needs from its user, settled before anything is built.

1. **Analyse** — one decision (``analysis``) lists the credentials, service URLs,
   account settings, facts, integrations and databases the build needs.
2. **Match** — each item is matched against the vault, the Tool Service environment,
   the registered connectors and the database connections (``resolve``); certain
   matches are used without asking.
3. **Ask** — the user settles the rest (``ask``): pick a vault entry, type a fact,
   skip with an alternative, add it later, choose a connector or code, pick a
   database connection, or stop the build.
4. **Apply** — later prompts and code specifications are told what was settled
   (``guidance``), and a workflow plan is changed to the user's choices (``apply``).

The code pipeline checks again after a specification is written (R4b, ``code_check``),
because only then are the exact secret names known.

Values never travel through this package: an answer names a vault entry, and generated
code receives the value only when it runs.

Modules: ``models`` (items and vocabulary), ``analysis``, ``resolve``, ``ask``,
``guidance``, ``apply``, ``layer`` (``BuildPrerequisitesLayer``) and ``code_check``.
"""
