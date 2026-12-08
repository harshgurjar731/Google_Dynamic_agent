"""Accounts, workspaces and role-based access control (RBAC).

- Platform admins (``auth_admins``) manage workspaces, users, roles, other admins and
  platform Settings. They have no workspace and do not build anything.
- Users (``auth_users``) belong to one or more workspaces, with a role in each, and
  work in one workspace at a time.
- A workspace is one service-account key. Every Google Cloud call a user makes uses
  their active workspace's credentials. Who may do what is decided locally; Google
  Cloud never sees these accounts.
- Auth configuration comes only from the environment, never from the Settings page:
  a guard the guarded API can change is no guard.
"""
