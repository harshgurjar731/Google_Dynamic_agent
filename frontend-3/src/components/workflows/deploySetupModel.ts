/**
 * The deployment manifest types and the setup form's state, request and validation. Mirrors the
 * backend `DeploymentManifest` and `DeploymentSetup` (`workflow_engine/models.py`).
 */
import type { DeploymentManifest as ApiManifest, DeploymentPackageBody } from "@/api";

export type DeploymentManifest = ApiManifest;
export type DeploymentAgentSpec = ApiManifest["agents"][number];
/** purpose "activity" is a workflow step; "tool" is called by an agent. */
export type DeploymentDynamicTool = ApiManifest["dynamic_tools"][number];
export type DeploymentConnector = ApiManifest["connectors"][number];
export type DeploymentSetupField = ApiManifest["setup"][number];
export type DeploymentDatabase = NonNullable<ApiManifest["databases"]>[number];

export interface SetupState {
  env: Record<string, string>;
  sqlMode: "container" | "external";
  sqlUrl: string;
  seedSql: string;
  useVault: boolean;
}

export function emptySetup(manifest?: DeploymentManifest | null): SetupState {
  const env: Record<string, string> = {};
  for (const f of manifest?.setup ?? []) if (f.default) env[f.key] = String(f.default);
  return {
    env,
    sqlMode: "container",
    sqlUrl: "",
    seedSql: "",
    useVault: (manifest?.setup ?? []).some((f) => f.in_vault),
  };
}

export function setupRequest(
  manifest: DeploymentManifest,
  state: SetupState,
): DeploymentPackageBody {
  const env: Record<string, string> = {};
  for (const [k, v] of Object.entries(state.env)) if (v.trim()) env[k] = v.trim();
  const body: DeploymentPackageBody = { env, use_vault: state.useVault };
  if (manifest.uses_sql_tools) {
    body.sql = {
      mode: state.sqlMode,
      url: state.sqlMode === "external" ? state.sqlUrl.trim() || null : null,
      seed_sql: state.seedSql.trim() || null,
    };
  }
  return body;
}

/** What still blocks the package; a blank vault-backed field is not a problem when the vault fills it. */
export function setupProblems(manifest: DeploymentManifest, state: SetupState): string[] {
  const out: string[] = [];
  for (const f of manifest.setup ?? []) {
    if (f.required === false) continue;
    const v = (state.env[f.key] ?? "").trim();
    if (v) continue;
    if (state.useVault && f.in_vault) continue;
    if (f.default) continue;
    out.push(`${f.label || f.key} is required`);
  }
  if (manifest.uses_sql_tools && state.sqlMode === "external" && !state.sqlUrl.trim())
    out.push("The SQL database URL is required");
  return out;
}
