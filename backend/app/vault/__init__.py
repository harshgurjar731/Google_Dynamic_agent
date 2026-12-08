"""The Vault: encrypted storage for the credentials, service URLs and settings that
tools, activities and connectors need to reach third-party services (Settings → Vault).

- Values never go back to the browser. A value is written once. Non-sensitive values,
  such as a base URL, may be shown; sensitive ones only when revealing is switched on.
- Generated code never sees the vault. It lists the names it needs (``secrets`` in its
  specification) and receives the values as ``kwargs["_secrets"]`` when it runs.
- Modules: ``crypto`` (Fernet encryption with rotatable master keys), ``models`` (the
  tables), ``store`` (create/read/update/delete, resolution, matching and rotation),
  ``redact`` (scrubbing values out of output), ``guard`` (the optional admin token).
"""
