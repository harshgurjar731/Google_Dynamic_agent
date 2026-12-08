"""Knowledge: short items filed on the catalog, in two kinds.

- reference: industry knowledge — what an industry, domain or subdomain involves. Read
  while planning (``IndustryKnowledgeLayer``) and by tool/activity code generation, via
  ``industry`` (retrieval, ranking, rendering), ``industry_pipeline`` (the per-run
  contract) and ``industry_ingest`` (documents and packs). Built agents no longer read it
  at run time; ``reference`` is the seed-and-CRUD surface kept for older callers.
- guidance: how to build. The build pipelines read it through ``KnowledgeContextLayer``
  (``retrieval``, ``pipeline``), after ``ingest`` extracts (``extract``), distils
  (``distill``), embeds (``embed``) and stores (``store``) it.
"""
