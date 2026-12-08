"""Tool safety rules: what the AI may not design, request or build as a tool
(Settings page). Rules apply at guidance points (added to prompts) or screen points (a
check before code is built). Every rule ships switched off.

- ``store``: the points, strictness levels, built-in rules and CRUD.
- ``apply``: prompt guidance and the screening verdict.
- ``models``: the ``tool_safety_rules`` table.
"""
