/** Typed client for /api/databases. A password is sent once (create, or when changed) and is never returned. */
import { del, get, patch, post } from "./client";

const e = encodeURIComponent;

export type DatabaseEngine = "postgresql" | "mysql" | "mariadb" | "mssql" | "sqlite";
export type DatabaseAccess = "read_only" | "read_write";

export interface DatabaseEngineInfo {
  engine: DatabaseEngine;
  label: string;
  default_port: number | null;
  supports_schemas: boolean;
  driver_installed: boolean;
  pip: string;
}

export interface DatabaseColumn {
  name: string;
  type: string;
  nullable: boolean;
  primary_key: boolean;
}

export interface DatabaseTable {
  name: string;
  columns: DatabaseColumn[];
  error?: string | undefined;
}

export interface DatabaseQueryActivity {
  id: string;
  name: string;
  description: string;
  connection_name: string;
  sql: string;
  mode: "read" | "write";
  input_schema: Record<string, unknown>;
  output_schema: Record<string, unknown>;
  returns: "one" | "many";
  param_map: Record<string, string>;
  output_path: string;
  max_rows: number;
  workflow_name: string;
  capability_id: string;
  version: number;
}

export interface DatabaseTestResult {
  ok: boolean;
  error?: string | undefined;
  latency_ms: number;
  server_version?: string | undefined;
  tables: string[];
  table_count?: number | undefined;
  engine?: string | undefined;
  schema_error?: string | undefined;
}

export interface DatabaseConnection {
  id: string;
  name: string;
  label: string;
  description: string;
  engine: DatabaseEngine;
  engine_label: string;
  host: string;
  port: number | null;
  database: string;
  username: string;
  ssl_mode: string;
  schema_name: string;
  options: Record<string, unknown>;
  access: DatabaseAccess;
  allowed_tables: string[];
  secret_name?: string | undefined;
  has_password?: boolean | undefined;
  status: "ok" | "failed" | "untested";
  last_error?: string | null | undefined;
  last_tested_at?: string | null | undefined;
  table_count: number;
  tables: string[];
  origin: "settings" | "build" | "import";
  origin_ref?: string | null | undefined;
  driver_installed: boolean;
  created_at?: string | undefined;
  updated_at?: string | undefined;
  schema?: DatabaseTable[] | undefined;
  queries?: DatabaseQueryActivity[] | undefined;
  test?: DatabaseTestResult | undefined;
}

export interface DatabaseForm {
  name?: string | undefined;
  label?: string | undefined;
  description?: string | undefined;
  engine?: DatabaseEngine | undefined;
  host?: string | undefined;
  port?: number | string | null | undefined;
  database?: string | undefined;
  username?: string | undefined;
  password?: string | undefined;
  ssl_mode?: string | undefined;
  schema_name?: string | undefined;
  options?: Record<string, unknown> | undefined;
  url?: string | undefined;
  access?: DatabaseAccess | undefined;
  allowed_tables?: string[] | undefined;
  save_untested?: boolean | undefined;
  origin?: "settings" | "build" | undefined;
  origin_ref?: string | undefined;
}

export interface DatabasesOverview {
  connections: DatabaseConnection[];
  engines: DatabaseEngineInfo[];
  ssl_modes: string[];
  vault_enabled: boolean;
  admin_token_required: boolean;
}

export interface DatabasePreview {
  kind: "read";
  columns: string[];
  rows: Array<Record<string, unknown>>;
  row_count: number;
  truncated: boolean;
}

export const databasesApi = {
  overview: () => get<DatabasesOverview>("/api/databases"),
  test: (form: DatabaseForm) => post<DatabaseTestResult>("/api/databases/test", form),
  create: (form: DatabaseForm) => post<DatabaseConnection>("/api/databases", form),
  get: (ref: string) => get<DatabaseConnection>(`/api/databases/${e(ref)}`),
  update: (ref: string, form: Partial<DatabaseForm>) =>
    patch<DatabaseConnection>(`/api/databases/${e(ref)}`, form),
  remove: (ref: string) => del<{ deleted: boolean }>(`/api/databases/${e(ref)}`),
  retest: (ref: string) => post<DatabaseConnection>(`/api/databases/${e(ref)}/test`),
  preview: (ref: string, sql: string, params: Record<string, unknown> = {}) =>
    post<DatabasePreview>(`/api/databases/${e(ref)}/preview`, { sql, params }),
  queries: (connection = "") =>
    get<{ queries: DatabaseQueryActivity[] } | DatabaseQueryActivity[]>("/api/databases/queries", {
      params: connection ? { connection } : {},
    }).then((r) => (Array.isArray(r) ? r : (r.queries ?? []))),
  updateQuery: (name: string, body: Partial<DatabaseQueryActivity>) =>
    patch<DatabaseQueryActivity>(`/api/databases/queries/${e(name)}`, body),
  removeQuery: (name: string) => del<{ deleted: boolean }>(`/api/databases/queries/${e(name)}`),
};
