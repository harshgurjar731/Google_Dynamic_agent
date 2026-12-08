"""Database connections: the user's own databases, connected once and used by agents
(native tools) and by workflow steps (saved query activities).

Where the state lives:
- the connection row (no secrets) is in ``database_connections``;
- the full URL, password included, is in the vault as ``<NAME>_URL``;
- query activities are in ``database_queries``.

Modules: ``models``, ``engines`` (connect, test, introspect, one guarded statement),
``store`` (connection CRUD), ``queries`` (query activities), ``tools`` (the agent tools
``query_database`` / ``describe_database``) and ``portable`` (deployment packages).

Generated tool and activity code never connects to a database: the Tool Service
sandbox forbids ``sqlalchemy``/``socket`` and blocks the network, which is why database
access is a platform-run tool.
"""
