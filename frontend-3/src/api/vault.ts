/**
 * The vault API. Values go in and never come back out, except as hints, non-sensitive
 * values, or an audited reveal. The X-Vault-Token header is added by client.ts.
 */
import { del, get, patch, post, put } from "./client";

const e = encodeURIComponent;

export type VaultStatus = "active" | "expired" | "disabled";

/** `store._to_dict`: never the value itself. */
export interface VaultSecret {
  id: string;
  name: string;
  label: string;
  kind: string;
  kind_label: string;
  service: string;
  description: string;
  sensitive: boolean;
  tags: string[];
  allowed_consumers: string[];
  /** For example "••••3f9a". */
  hint?: string | null | undefined;
  has_value: boolean;
  version: number;
  disabled: boolean;
  expires_at?: string | null | undefined;
  value_changed_at?: string | null | undefined;
  last_used_at?: string | null | undefined;
  last_used_by?: string | null | undefined;
  use_count: number;
  /** settings | build | connector | import */
  origin: string;
  origin_ref?: string | null | undefined;
  key_id?: string | null | undefined;
  created_at?: string | null | undefined;
  updated_at?: string | null | undefined;
  status: VaultStatus;
  expiring_soon: boolean;
  rotation_due: boolean;
  old_key: boolean;
  /** Only from `get`: the consumers that have used it. */
  used_by?: string[] | undefined;
}

export interface VaultKind {
  label: string;
  sensitive: boolean;
  placeholder: string;
}

export interface VaultKeyStatus {
  source: string;
  primary_key_id?: string | null | undefined;
  key_ids?: string[] | undefined;
  key_file?: string | null | undefined;
  on_old_key?: number | null | undefined;
  error?: string | null | undefined;
}

export interface VaultSummary {
  total: number;
  active: number;
  expired: number;
  disabled: number;
  attention: number;
  on_old_key: number;
}

export interface VaultOverview {
  secrets: VaultSecret[];
  kinds: Record<string, VaultKind>;
  summary: VaultSummary;
  key: VaultKeyStatus;
  enabled: boolean;
  allow_reveal: boolean;
  admin_token_required: boolean;
  env_fallback: boolean;
}

export interface VaultSecretInput {
  name: string;
  value: string;
  label?: string | null | undefined;
  kind?: string | undefined;
  service?: string | undefined;
  description?: string | undefined;
  sensitive?: boolean | null | undefined;
  tags?: string[] | undefined;
  allowed_consumers?: string[] | undefined;
  expires_at?: string | null | undefined;
  origin?: string | undefined;
  origin_ref?: string | null | undefined;
}

export interface VaultVersion {
  version: number;
  hint?: string | null | undefined;
  key_id?: string | null | undefined;
  current: boolean;
  created_at?: string | null | undefined;
}

export interface VaultAuditEntry {
  id: number;
  at: string;
  action: string;
  secret_id?: string | null | undefined;
  secret_name?: string | null | undefined;
  actor?: string | null | undefined;
  consumer?: string | null | undefined;
  outcome?: string | null | undefined;
  detail?: string | null | undefined;
}

export interface VaultCandidate {
  id: string;
  name: string;
  label?: string | null | undefined;
  kind?: string | undefined;
  service?: string | undefined;
  hint?: string | null | undefined;
  score?: number | undefined;
}

export const vaultApi = {
  overview: () => get<VaultOverview>("/api/vault"),
  get: (ref: string) => get<VaultSecret>(`/api/vault/secrets/${e(ref)}`),
  create: (body: VaultSecretInput) => post<VaultSecret>("/api/vault/secrets", body),
  update: (
    ref: string,
    body: Partial<Omit<VaultSecretInput, "value" | "name">> & {
      disabled?: boolean;
      clear_expiry?: boolean;
    },
  ) => patch<VaultSecret>(`/api/vault/secrets/${e(ref)}`, body),
  setValue: (ref: string, value: string) =>
    put<VaultSecret>(`/api/vault/secrets/${e(ref)}/value`, { value }),
  reveal: (ref: string) =>
    post<{ value: string; name?: string }>(`/api/vault/secrets/${e(ref)}/reveal`),
  versions: (ref: string) =>
    get<{ versions: VaultVersion[] } | VaultVersion[]>(
      `/api/vault/secrets/${e(ref)}/versions`,
    ).then((r) => (Array.isArray(r) ? r : (r.versions ?? []))),
  rollback: (ref: string, version: number) =>
    post<VaultSecret>(`/api/vault/secrets/${e(ref)}/rollback`, { version }),
  remove: (ref: string) => del<{ deleted: boolean }>(`/api/vault/secrets/${e(ref)}`),
  status: (names: string[], consumer = "") =>
    get<{ secrets: Record<string, { exists: boolean; usable?: boolean; reason?: string }> }>(
      "/api/vault/status",
      {
        params: { names: names.join(","), ...(consumer ? { consumer } : {}) },
      },
    ),
  toolRequirements: (tools: string[]) =>
    get<Record<string, unknown>>("/api/vault/tool-requirements", {
      params: { tools: tools.join(",") },
    }),
  audit: (params: { secret_id?: string; action?: string; limit?: number } = {}) =>
    get<{ events: VaultAuditEntry[] } | VaultAuditEntry[]>("/api/vault/audit", { params }).then(
      (r) => (Array.isArray(r) ? r : (r.events ?? [])),
    ),
  candidates: (
    params: { name?: string; service?: string; label?: string; kind?: string; limit?: number } = {},
  ) =>
    get<{ candidates: VaultCandidate[] } | VaultCandidate[]>("/api/vault/candidates", {
      params,
    }).then((r) => (Array.isArray(r) ? r : (r.candidates ?? []))),
  rotateKey: () =>
    post<{ rotated: number; failed: number; primary_key_id: string }>("/api/vault/rotate-key"),
  generateKey: () => post<{ key: string; instructions: string }>("/api/vault/generate-key"),
};

/** The vault admin token, kept for the tab only; client.ts sends it as X-Vault-Token. */
export const vaultToken = {
  get: (): string =>
    typeof window === "undefined" ? "" : (sessionStorage.getItem("vault_admin_token") ?? ""),
  set: (token: string): void => {
    if (typeof window === "undefined") return;
    if (token) sessionStorage.setItem("vault_admin_token", token);
    else sessionStorage.removeItem("vault_admin_token");
  },
};
