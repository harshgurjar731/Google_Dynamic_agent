/** Accounts and administration API: session, workspace switch, password, profile,
 *  sessions, invite/reset links, public status and the platform admin console.
 *  Every path segment goes through encodeURIComponent. */
import type { TraceDetail, TraceRow } from "./observability";
import { del, get, patch, post, put } from "./client";

const e = encodeURIComponent;

export interface WorkspaceMembershipSummary {
  workspace_id: string;
  workspace_name: string;
  workspace_disabled?: boolean | undefined;
  role_id: string | null;
  role_name: string | null;
}

export interface AccountFlags {
  last_login_at?: string | null | undefined;
  password_changed_at?: string | null | undefined;
  created_at?: string | null | undefined;
}

export interface SessionUser extends AccountFlags {
  id: string;
  kind: "user" | "admin";
  email: string;
  name: string;
  must_change_password: boolean;
  workspace?:
    { id: string; name: string; role_id: string | null; role_name: string | null } | undefined;
  permissions?: string[] | undefined;
  workspaces?: WorkspaceMembershipSummary[] | undefined;
}

export interface SessionResponse {
  user: SessionUser | null;
  admin: SessionUser | null;
}

export interface SessionRow {
  public_id: string;
  current?: boolean | undefined;
  created_at?: string | null | undefined;
  last_seen_at?: string | null | undefined;
  expires_at?: string | null | undefined;
  ip?: string | null | undefined;
  user_agent?: string | null | undefined;
}

export interface LinkInfo {
  kind: "invite" | "reset" | string;
  email?: string | undefined;
  name?: string | undefined;
  account_kind?: "user" | "admin" | string | undefined;
  workspace_name?: string | undefined;
  expires_at?: string | undefined;
}

export interface StatusResponse {
  status: string;
  version?: string | undefined;
  setup_required?: boolean | undefined;
  [key: string]: unknown;
}

// ── admin types (backend app/auth/store.py serialisers, routes/admin.py, app/health.py) ──

/** Workspace key status: `valid`, `invalid`, `unchecked` (never checked) or `unverified`. */
export type KeyStatus = "valid" | "invalid" | "unchecked" | "unverified" | string;

/** The workspace's workflow worker as `routes/admin._worker_summary` / `workers.worker_for` give it. */
export interface WorkerSummary {
  enabled: boolean;
  stale: boolean;
  /** running | starting | stopped | crashed | idle | unknown */
  state: string;
  published_workflows: string[];
  deployment?: Record<string, unknown> | null | undefined;
  pid?: number | null | undefined;
  started_at?: string | number | null | undefined;
  restarts?: number | undefined;
  last_error?: string | null | undefined;
  updated_at?: string | number | null | undefined;
  detail?: string | undefined;
}

export interface AdminWorkspace {
  id: string;
  name: string;
  description: string;
  /** stored | platform */
  key_source: string;
  key_hint: string | null;
  key_fingerprint: string | null;
  key_version: number;
  key_status: KeyStatus;
  key_checked_at: string | null;
  key_error: string | null;
  key_rotated_at: string | null;
  is_default: boolean;
  disabled: boolean;
  members: number;
  created_at: string | null;
  updated_at: string | null;
  worker?: WorkerSummary | undefined;
  /** Row counts of what the workspace owns (detail only). */
  data?: Record<string, number> | undefined;
}

export interface KeyCheckResult {
  ok: boolean;
  status: string;
  message?: string | undefined;
  models?: string[] | undefined;
  hint?: string | undefined;
}

export interface RotateResult extends AdminWorkspace {
  /** true: same project; false: a different one (confirmed); null: nothing to compare with. */
  same_project: boolean | null;
}

export interface WorkspaceMember {
  user_id: string;
  email: string;
  name: string;
  status: string;
  role_id: string | null;
  role_name: string | null;
}

export interface AdminUser {
  id: string;
  email: string;
  name: string;
  /** invited | active | disabled | deleted */
  status: string;
  must_change_password: boolean;
  locked: boolean;
  locked_until: string | null;
  failed_logins: number;
  last_login_at: string | null;
  last_workspace_id: string | null;
  created_at: string | null;
  updated_at: string | null;
  memberships?: WorkspaceMembershipSummary[] | undefined;
  /** Detail only. */
  active_sessions?: number | undefined;
  pending_link?: AdminLink | null | undefined;
  password_changed_at?: string | null | undefined;
  activity?: AuditEvent[] | undefined;
}

export interface AdminRole {
  id: string;
  name: string;
  description: string;
  permissions: string[];
  system: boolean;
  system_key: string | null;
  members: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface AdminAccount {
  id: string;
  email: string;
  name: string;
  status: string;
  must_change_password: boolean;
  locked: boolean;
  last_login_at: string | null;
  created_at: string | null;
  pending_link?: AdminLink | null | undefined;
}

/**
 * An invite or reset link. Issued links carry `link` (a site path such as `/invite/<token>`);
 * a pending one (`pending_link`) only says it exists and when it expires.
 */
export interface AdminLink {
  kind?: "invite" | "reset" | string | undefined;
  link?: string | undefined;
  url?: string | undefined;
  token?: string | undefined;
  expires_at?: string | null | undefined;
}

export interface PermissionDef {
  key: string;
  group: string;
  label: string;
  description: string;
  shared?: boolean | undefined;
}

export interface SystemRoleDef {
  key: string;
  name: string;
  description: string;
  permissions: string[];
}

export interface AdminOverview {
  users: { total: number; [status: string]: number };
  workspaces: number;
  workspaces_with_key_problems: Array<{
    id: string;
    name: string;
    key_status: KeyStatus;
    key_error: string | null;
  }>;
  roles: number;
  admins: number;
  active_sessions: number;
  sign_ins_24h: number;
  sign_in_failures_24h: number;
  recent: AuditEvent[];
}

/** One component of the health report (`app/health.Check`). */
export interface HealthComponent {
  key: string;
  name: string;
  /** ok | degraded | down | off | notice */
  state: string;
  /** critical | major | minor */
  severity: string;
  message: string;
  impact: string;
  latency_ms: number | null;
  details: Record<string, unknown>;
}

export interface AdminHealthRow {
  id: string;
  name: string;
  disabled: boolean;
  key_status: KeyStatus;
  key_error: string | null;
  worker_state: string;
  worker_stale: boolean;
  published_workflows: number;
  restarts: number;
  last_error: string | null;
}

export interface AdminHealth {
  /** operational | degraded | outage */
  status: string;
  headline: string;
  components: HealthComponent[];
  workspaces: AdminHealthRow[];
  version: string;
  /** Epoch seconds. */
  checked_at: number;
  uptime_seconds?: number | undefined;
}

export interface AuditEvent {
  id: number;
  at: string | null;
  actor_kind: string | null;
  actor_id: string | null;
  actor_email: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  workspace_id: string | null;
  /** ok | denied | failed */
  outcome: string | null;
  detail: Record<string, unknown> | null;
  ip: string | null;
}

export interface AuditSubject {
  id: string;
  name: string | null;
  email: string | null;
  status: string | null;
}

export interface AuditEventDetail extends AuditEvent {
  actor: AuditSubject | null;
  target: AuditSubject | null;
  related: AuditEvent[];
  older_id: number | null;
  newer_id: number | null;
}

/** Who acted, resolved from the span's `enduser.id`; unknown when the account no longer exists. */
export type ActivityActor =
  | {
      kind: "user" | "admin";
      id: string;
      email: string | null;
      name: string | null;
      status: string | null;
    }
  | { ref: string; status: "unknown" };

export interface ActivityRow extends TraceRow {
  actor_ref?: string | null | undefined;
  http_status?: number | string | null | undefined;
  http_method?: string | null | undefined;
  http_route?: string | null | undefined;
  workspace_name?: string | null | undefined;
  read_from?: string | undefined;
  actor: ActivityActor | null;
}

export interface ActivityError {
  workspace_id: string;
  workspace_name?: string | null | undefined;
  /** no_key | read_failed */
  code: string;
  message: string;
}

export interface ActivityPage {
  enabled: boolean;
  items: ActivityRow[];
  cursor: string | null;
  has_more: boolean;
  errors: ActivityError[];
}

export interface ActivityTrace extends TraceDetail {
  actor: ActivityActor | null;
  workspace: { id: string; name: string };
}

// ── APIs ────────────────────────────────────────────────────────────────

export const statusApi = {
  get: () => get<StatusResponse>("/api/status"),
};

export const authApi = {
  session: () => get<SessionResponse>("/api/auth/session"),
  login: (email: string, password: string) =>
    post<SessionResponse>("/api/auth/login", { email, password }),
  logout: () => post<{ ok: boolean }>("/api/auth/logout"),
  logoutAll: () => post<{ ok: boolean }>("/api/auth/logout-all"),
  switchWorkspace: (workspace_id: string) =>
    post<SessionResponse>("/api/auth/workspace", { workspace_id }),
  changePassword: (current_password: string, new_password: string) =>
    post<{ ok: boolean }>("/api/auth/password", { current_password, new_password }),
  updateProfile: (name: string) => patch<SessionUser>("/api/auth/profile", { name }),
  sessions: () => get<{ sessions: SessionRow[] } | SessionRow[]>("/api/auth/sessions"),
  revokeSession: (publicId: string) => del<{ ok: boolean }>(`/api/auth/sessions/${e(publicId)}`),
  linkInfo: (token: string) => get<LinkInfo>(`/api/auth/links/${e(token)}`),
  acceptLink: (token: string, password: string, name?: string) =>
    post<SessionResponse>(`/api/auth/links/${e(token)}`, name ? { password, name } : { password }),
};

const A = "/api/admin";

/** Created accounts carry their invite link as a bare path; give it the AdminLink shape. */
function withLink<T extends { link?: unknown }>(
  r: T,
): Omit<T, "link"> & { link: AdminLink | null } {
  const { link, ...rest } = r;
  return { ...rest, link: typeof link === "string" ? { kind: "invite", link } : null };
}

export const adminApi = {
  // auth
  login: (email: string, password: string) =>
    post<{ ok: boolean; must_change_password: boolean }>(`${A}/auth/login`, { email, password }),
  logout: () => post<{ ok: boolean }>(`${A}/auth/logout`),
  me: () => get<SessionUser>(`${A}/auth/me`),
  changePassword: (current_password: string, new_password: string) =>
    post<{ ok: boolean }>(`${A}/auth/password`, { current_password, new_password }),
  sessions: () => get<{ sessions: SessionRow[] } | SessionRow[]>(`${A}/auth/sessions`),
  revokeSession: (publicId: string) => del<{ ok: boolean }>(`${A}/auth/sessions/${e(publicId)}`),

  overview: () => get<AdminOverview>(`${A}/overview`),
  permissions: () =>
    get<{ permissions: PermissionDef[]; system_roles: SystemRoleDef[] }>(`${A}/permissions`),

  // workspaces — the credential text travels in `credentials`
  workspaces: () =>
    get<{ workspaces: AdminWorkspace[] }>(`${A}/workspaces`).then((r) => r.workspaces ?? []),
  workspace: (id: string) => get<AdminWorkspace>(`${A}/workspaces/${e(id)}`),
  checkKey: (credentials: string) =>
    post<KeyCheckResult>(`${A}/workspaces/check-key`, { credentials }),
  createWorkspace: (body: { name: string; description?: string; credentials?: string }) =>
    post<AdminWorkspace>(`${A}/workspaces`, body),
  updateWorkspace: (
    id: string,
    body: { name?: string; description?: string; disabled?: boolean },
  ) => patch<AdminWorkspace>(`${A}/workspaces/${e(id)}`, body),
  deleteWorkspace: (id: string) => del<{ deleted: boolean }>(`${A}/workspaces/${e(id)}`),
  recheckKey: (id: string) => post<AdminWorkspace>(`${A}/workspaces/${e(id)}/check`),
  rotateKey: (id: string, credentials: string, allow_other_workspace = false) =>
    post<RotateResult>(`${A}/workspaces/${e(id)}/rotate-key`, {
      credentials,
      allow_other_workspace,
    }),
  members: (id: string) =>
    get<{ members: WorkspaceMember[] }>(`${A}/workspaces/${e(id)}/members`).then(
      (r) => r.members ?? [],
    ),

  // users
  users: (params: { q?: string; workspace_id?: string; status?: string } = {}) =>
    get<{ users: AdminUser[] }>(`${A}/users`, { params }).then((r) => r.users ?? []),
  user: (id: string) => get<AdminUser>(`${A}/users/${e(id)}`),
  /** At least one membership is required. */
  createUser: (body: {
    email: string;
    name?: string;
    memberships: Array<{ workspace_id: string; role_id: string }>;
  }) => post<AdminUser & { link?: string }>(`${A}/users`, body).then(withLink),
  updateUser: (id: string, body: { name?: string; email?: string }) =>
    patch<AdminUser>(`${A}/users/${e(id)}`, body),
  setMemberships: (id: string, memberships: Array<{ workspace_id: string; role_id: string }>) =>
    put<AdminUser>(`${A}/users/${e(id)}/memberships`, { memberships }),
  userLink: (id: string) => post<AdminLink>(`${A}/users/${e(id)}/link`),
  disableUser: (id: string) => post<AdminUser>(`${A}/users/${e(id)}/disable`),
  enableUser: (id: string) => post<AdminUser>(`${A}/users/${e(id)}/enable`),
  unlockUser: (id: string) => post<AdminUser>(`${A}/users/${e(id)}/unlock`),
  revokeUserSessions: (id: string) =>
    post<{ revoked: number }>(`${A}/users/${e(id)}/sessions/revoke`),
  deleteUser: (id: string) => del<Record<string, unknown>>(`${A}/users/${e(id)}`),

  // roles
  roles: () => get<{ roles: AdminRole[] }>(`${A}/roles`).then((r) => r.roles ?? []),
  role: (id: string) => get<AdminRole>(`${A}/roles/${e(id)}`),
  createRole: (body: { name: string; description?: string; permissions: string[] }) =>
    post<AdminRole>(`${A}/roles`, body),
  updateRole: (id: string, body: { name?: string; description?: string; permissions?: string[] }) =>
    patch<AdminRole>(`${A}/roles/${e(id)}`, body),
  deleteRole: (id: string, reassignTo?: string) =>
    del<{ deleted: boolean; reassigned: number }>(
      `${A}/roles/${e(id)}`,
      reassignTo ? { params: { reassign_to: reassignTo } } : undefined,
    ),

  // admins
  admins: () => get<{ admins: AdminAccount[]; me: string }>(`${A}/admins`),
  createAdmin: (body: { email: string; name?: string }) =>
    post<AdminAccount & { link?: string }>(`${A}/admins`, body).then(withLink),
  updateAdmin: (id: string, body: { name?: string; disabled?: boolean }) =>
    patch<AdminAccount>(`${A}/admins/${e(id)}`, body),
  adminLink: (id: string) => post<AdminLink>(`${A}/admins/${e(id)}/link`),
  deleteAdmin: (id: string) => del<Record<string, unknown>>(`${A}/admins/${e(id)}`),

  // health, audit, activity
  health: (refresh = false) =>
    get<AdminHealth>(`${A}/health`, { params: refresh ? { refresh } : {} }),
  audit: (
    params: {
      limit?: number;
      offset?: number;
      /** An action name, or "auth" for every sign-in related action. */
      action?: string;
      actor?: string;
      workspace_id?: string;
      target_id?: string;
    } = {},
  ) =>
    get<{ items: AuditEvent[]; total: number; limit: number; offset: number }>(`${A}/audit`, {
      params,
    }),
  auditEvent: (id: string | number) => get<AuditEventDetail>(`${A}/audit/${e(String(id))}`),
  activity: (
    params: {
      workspace_id?: string;
      user_id?: string;
      kind?: string;
      status?: "ok" | "error";
      q?: string;
      hours?: number;
      page_size?: number;
      cursor?: string;
    } = {},
  ) => get<ActivityPage>(`${A}/logs`, { params }),
  activityTrace: (workspaceId: string, traceId: string) =>
    get<ActivityTrace>(`${A}/logs/${e(workspaceId)}/traces/${e(traceId)}`),
};

/** Lists sometimes arrive bare and sometimes wrapped; take the array either way. */
export function listOf<T>(
  value: T[] | Record<string, unknown> | null | undefined,
  key: string,
): T[] {
  if (Array.isArray(value)) return value;
  const inner = value ? (value as Record<string, unknown>)[key] : undefined;
  return Array.isArray(inner) ? (inner as T[]) : [];
}
