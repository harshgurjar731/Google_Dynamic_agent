"""Google Cloud adapters behind ``app.providers.client.AIClient``.

llm, messages, models_catalog (Gemini on Vertex AI); embeddings; ocr (Document AI);
speech (Speech-to-Text v2); safety (Gemini classifier + Model Armor); agent_registry,
agent_runtime, conversations; rag_engine (Vertex AI RAG Engine); storage (GCS);
builtin_tools; connectors, connector_oauth (MCP); tracing, trace_reader (Cloud Trace,
Cloud Logging); credentials, clients.

Deliberately import-free: adapters are imported lazily by ``client.py`` so that
importing one module (for example ``messages`` in tests) does not load every SDK.
"""
