"""Process knowledge: business-process documents that ground agent and workflow design.

- ``templates``: the JSON Schemas documents follow (built-in v1+v2+v3, scoped, versioned);
- ``validation``: the one checker (file, schema, meaning, placement);
- ``levels``: business/technical controls and KPIs read as one list;
- ``store``: documents, versions and usage;
- ``resolver``: which documents a build uses;
- ``context``: per-layer views of those documents;
- ``pipeline``: the contract layers call, a no-op when the feature is off;
- ``ai``: fix or draft a document, never saving it;
- ``recommendations``: import transformation recommendations as documents.

Processes are concepts in the catalog's ``process`` scheme, linked to their domains.
"""
