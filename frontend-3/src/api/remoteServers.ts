/**
 * Remote servers: the provider catalog, server CRUD, tests and checks, console commands,
 * builds, workflow deployments, Brev provisioning, provider accounts and remote workflows.
 * Account status runs the provider's CLI, so its query key sits outside the server-list prefix.
 */
import { del, get, post, put } from "./client";

const B = "/api/remote-servers";
const e = encodeURIComponent;

export type ServerPurpose = "tool" | "workflow";
/** Server ids are integers on the backend; route params arrive as strings. */
export type ServerId = number | string;

export interface ProviderField {
  key: string;
  label: string;
  type: "text" | "password" | "number" | "select" | "textarea" | string;
  required: boolean;
  secret: boolean;
  group: "connection" | "deployment" | "provider" | string;
  default?: unknown;
  placeholder?: string | undefined;
  help?: string | undefined;
  options?: Array<{ value: string; label: string }> | undefined;
  /** `{key: value | [values]}`: shown only while every key matches. */
  show_if?: Record<string, string | string[]> | undefined;
}

/** `providers.py` account block: a CLI login (Brev) or cloud API credentials. */
export interface ProviderAccountSpec {
  kind: "cli" | "api";
  label: string;
  console_url?: string | undefined;
  /** Server config keys that identify the instance in the account's listing. */
  match: string[];
  description?: string | undefined;
  fields: ProviderField[];
}

export interface RemoteProvider {
  id: string;
  label: string;
  transport: "http" | "ssh" | string;
  purposes: ServerPurpose[];
  description?: string | undefined;
  fields: ProviderField[];
  hints?: string[] | undefined;
  /** Host and key come from provisioning (Brev): nothing to test before saving. */
  provisioned?: boolean | undefined;
  account?: ProviderAccountSpec | undefined;
}

export interface CommandPreset {
  id: string;
  label: string;
  scope: "workflow" | "server" | string;
  command: string;
  long_running?: boolean | undefined;
}

export interface ProviderCatalog {
  purposes: Record<ServerPurpose, { label: string; description: string }>;
  providers: RemoteProvider[];
  workflow_actions: Array<{ id: string; label: string }>;
  command_presets: CommandPreset[];
}

export type CheckStatus = "pass" | "warn" | "fail" | "skip";

export interface CheckItem {
  id: string;
  label: string;
  status: CheckStatus | string;
  detail: string;
  [key: string]: unknown;
}

/** `checks.run_checks`: overall status, one row per check, and the host facts (SSH). */
export interface CheckResult {
  status: "healthy" | "degraded" | "unreachable" | string;
  ok: boolean;
  reachable: boolean;
  checked_at?: string | undefined;
  duration_ms?: number | undefined;
  checks: CheckItem[];
  system?: Record<string, string> | undefined;
  [key: string]: unknown;
}

export interface RemoteServer {
  id: number;
  name: string;
  url: string;
  description: string;
  purpose: ServerPurpose;
  provider: string;
  provider_label: string;
  transport: string;
  config: Record<string, unknown>;
  secrets_set: string[];
  last_status?: string | null | undefined;
  last_checked_at?: string | null | undefined;
  created_at?: string | null | undefined;
  updated_at?: string | null | undefined;
  last_check?: CheckResult | null | undefined;
}

export interface RemoteServerInput {
  name: string;
  description?: string | undefined;
  purpose: ServerPurpose;
  provider: string;
  config: Record<string, unknown>;
  /** A value replaces a stored secret, "" (or a missing key) keeps it, null clears it. */
  secrets?: Record<string, string | null> | undefined;
  url?: string | undefined;
  /** The form's last test result, saved as the first check. */
  initial_check?: CheckResult | null | undefined;
}

export type CreatedServer = RemoteServer & {
  provision_deployment_id?: number | undefined;
  provision_error?: string | undefined;
};

export type DeploymentStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface Deployment {
  id: number;
  server_id: number;
  /** Only on the cross-server listing (`/deployments?workflow_name=`). */
  server_name?: string | null | undefined;
  kind: string;
  target: string;
  status: DeploymentStatus | string;
  options: Record<string, unknown>;
  error?: string | null | undefined;
  created_at?: string | null | undefined;
  finished_at?: string | null | undefined;
  log?: string | undefined;
}

export const deploymentRunning = (d: { status?: string } | null | undefined) =>
  d?.status === "running" || d?.status === "queued";

export interface CloudInstance {
  ref: string;
  name: string;
  state: string;
  public_ip?: string | null | undefined;
  private_ip?: string | null | undefined;
  location?: string | null | undefined;
  config: Record<string, unknown>;
}

/** `accounts.status`. */
export interface ProviderAccount {
  provider: string;
  label?: string | undefined;
  kind?: "cli" | "api" | undefined;
  identity?: string | null | undefined;
  org?: string | null | undefined;
  orgs?: Array<{ id: string; name: string; active?: boolean }> | undefined;
  instances?: CloudInstance[] | undefined;
  settings?: Record<string, unknown> | undefined;
  state: "logged_in" | "logged_out" | "not_installed" | "error" | string;
  detail?: string | null | undefined;
  token_saved?: boolean | undefined;
  checked_at?: string | undefined;
}

export interface RemoteWorkflow {
  name: string;
  modified_at?: string | null | undefined;
  env?: boolean | undefined;
  generated_at?: string | null | undefined;
  containers: Array<{ name: string; state: string; status?: string }>;
}

export interface DeployWorkflowOptions {
  workflow_name: string;
  action?: string | undefined;
  custom_command?: string | undefined;
  env?: Record<string, string> | undefined;
  sql?:
    { mode?: "container" | "external"; url?: string | null; seed_sql?: string | null } | undefined;
  no_cache?: boolean | undefined;
  /** Target service-account key JSON (optional); the backend writes it as GOOGLE_SA_JSON_B64. */
  service_account_key?: string | undefined;
}

export interface SendToolResult {
  status: "sent" | "error" | string;
  tool?: string | undefined;
  error?: string | undefined;
  message?: string | undefined;
  deployment_id?: number | undefined;
}

export const remoteServersApi = {
  providers: () => get<ProviderCatalog>(`${B}/providers`),
  list: (purpose?: ServerPurpose) =>
    get<{ servers: RemoteServer[] }>(B, { params: purpose ? { purpose } : {} }).then(
      (r) => r.servers ?? [],
    ),
  get: (id: ServerId) => get<RemoteServer>(`${B}/${e(id)}`),
  create: (body: RemoteServerInput) => post<CreatedServer>(B, body),
  update: (id: ServerId, body: Partial<RemoteServerInput>) =>
    put<RemoteServer>(`${B}/${e(id)}`, body),
  remove: (id: ServerId) => del<{ deleted: string }>(`${B}/${e(id)}`),
  /** Tests an unsaved configuration. */
  test: (body: Partial<RemoteServerInput> & { server_id?: ServerId }) =>
    post<CheckResult>(`${B}/test`, body),
  check: (id: ServerId) =>
    post<CheckResult & { server_id: number; name: string }>(`${B}/${e(id)}/check`),
  checkAll: (purpose?: ServerPurpose) =>
    post<{ results: Array<CheckResult & { server_id: number; name: string }> }>(
      `${B}/check-all`,
      undefined,
      {
        params: purpose ? { purpose } : {},
      },
    ),
  remoteWorkflows: (id: ServerId) =>
    get<{ supported: boolean; workflows: RemoteWorkflow[] }>(`${B}/${e(id)}/remote-workflows`),
  runCommand: (
    id: ServerId,
    body: {
      command?: string | null;
      preset?: string | null;
      workflow?: string | null;
      timeout?: number;
    },
  ) => post<Deployment>(`${B}/${e(id)}/commands`, body),
  cancelCommand: (deploymentId: number | string) =>
    post<{ status: string }>(`${B}/deployments/${e(deploymentId)}/cancel`),
  build: (
    id: ServerId,
    body: {
      workflow: string;
      services?: string[];
      no_cache?: boolean;
      pull?: boolean;
      run_bootstrap?: boolean;
      start?: boolean;
      force_recreate?: boolean;
      remove_orphans?: boolean;
      build_args?: Record<string, string>;
      env?: Record<string, string>;
    },
  ) => post<Deployment>(`${B}/${e(id)}/build`, body),
  deleteWorkflow: (
    id: ServerId,
    body: {
      workflow: string;
      confirm?: string;
      stop_containers?: boolean;
      remove_volumes?: boolean;
      remove_images?: boolean;
    },
  ) => post<Deployment>(`${B}/${e(id)}/delete-workflow`, body),
  runWorkflow: (
    id: ServerId,
    body: { workflow: string; input?: Record<string, unknown>; deployment_name?: string | null },
  ) =>
    post<{
      execution_id: string;
      status: string;
      workflow_name: string;
      deployment_name: string;
      warnings: string[];
    }>(`${B}/${e(id)}/run-workflow`, body),

  accounts: () =>
    get<{ accounts: ProviderAccount[] }>(`${B}/accounts`).then((r) => r.accounts ?? []),
  account: (provider: string) => get<ProviderAccount>(`${B}/accounts/${e(provider)}`),
  login: (
    provider: string,
    body: {
      values?: Record<string, string>;
      remember?: boolean;
      token?: string | null;
      org?: string | null;
    },
  ) => post<ProviderAccount>(`${B}/accounts/${e(provider)}/login`, body),
  start: (provider: string, ref: string) =>
    post<ProviderAccount>(`${B}/accounts/${e(provider)}/start`, { ref }),
  setOrg: (provider: string, org: string) =>
    post<ProviderAccount>(`${B}/accounts/${e(provider)}/org`, { org }),
  logout: (provider: string) => post<ProviderAccount>(`${B}/accounts/${e(provider)}/logout`),

  provision: (id: ServerId) => post<Deployment>(`${B}/${e(id)}/provision`),
  sendTool: (id: ServerId, toolId: string) =>
    post<SendToolResult>(`${B}/${e(id)}/send-tool`, { tool_id: toolId }),
  deployWorkflow: (id: ServerId, body: DeployWorkflowOptions) =>
    post<Deployment>(`${B}/${e(id)}/deploy-workflow`, body),
  deployments: (id: ServerId) =>
    get<{ deployments: Deployment[] }>(`${B}/${e(id)}/deployments`).then(
      (r) => r.deployments ?? [],
    ),
  deployment: (deploymentId: number | string) =>
    get<Deployment>(`${B}/deployments/${e(deploymentId)}`),
  workflowDeployments: (workflowName: string, limit = 20) =>
    get<{ deployments: Deployment[] }>(`${B}/deployments`, {
      params: { workflow_name: workflowName, limit },
    }).then((r) => r.deployments ?? []),
};
