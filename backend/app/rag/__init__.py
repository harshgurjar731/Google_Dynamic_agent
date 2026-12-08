"""Graph RAG over the documents users upload.

Documents are retrieved two ways: the RAG library (semantic search, through the
built-in ``document_library`` tool) and a Neo4j knowledge graph extracted from the
same text. The library is strong on "what does it say"; the graph is strong on
traversal ("who is connected to whom"). Extraction produces a draft that a person
edits, and only ``commit`` writes nodes: nothing reaches the graph without human
approval.

Submodules: models, store, schema, graph_store, ingest, entities, library_ontology,
ontology_agent, optimizer, retrieval, domain_search, rag_tools, scope, inventory,
library_domain, timeline, unified_graph, prompts.
"""
