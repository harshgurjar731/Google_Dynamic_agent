"""Remote servers: deployment targets for dynamic tools and workflow packages.

- ``providers``: the catalog of server kinds
- ``secrets``: at-rest encryption
- ``store``: row/dict conversion, validation and secret merging
- ``checks``: connection diagnostics (DNS, TCP, TLS, HTTP, SSH and host facts)
- ``deployers``: pushing a tool or a workflow package
"""
