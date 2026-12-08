/**
 * The setup form for a deployment package: Worker, third-party credentials the tool code uses,
 * Connectors and Databases. A field left blank is filled from the vault when that switch is on.
 */
import { KeyRound } from "lucide-react";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";

import type {
  DeploymentDatabase,
  DeploymentManifest,
  DeploymentSetupField,
  SetupState,
} from "./deploySetupModel";

const GROUPS: Array<{
  key: NonNullable<DeploymentSetupField["group"]>;
  title: string;
  help: string;
}> = [
  { key: "worker", title: "Worker", help: "How the worker reaches Temporal and Google Cloud." },
  {
    key: "tool",
    title: "Third-party credentials",
    help: "Keys the generated tool code reads from its environment.",
  },
  {
    key: "connector",
    title: "Connectors",
    help: "Credentials for the connectors the workflow calls.",
  },
  {
    key: "database",
    title: "Databases",
    help: "Connection URLs for the databases the query activities use.",
  },
];

function Field({
  field,
  value,
  onChange,
  vaultFills,
}: {
  field: DeploymentSetupField;
  value: string;
  onChange: (v: string) => void;
  vaultFills: boolean;
}) {
  const id = `setup-${field.key}`;
  const placeholder = vaultFills && field.in_vault ? "From the vault" : (field.default ?? "");
  return (
    <div className="grid gap-1.5 sm:grid-cols-[220px_1fr] sm:items-start sm:gap-3">
      <Label htmlFor={id} className="pt-2 font-mono text-xs">
        {field.key}
        {field.required !== false && !field.default && (
          <span className="ml-0.5 text-red-400">*</span>
        )}
      </Label>
      <div className="space-y-1">
        <Input
          id={id}
          type={field.secret ? "password" : "text"}
          autoComplete="off"
          value={value}
          placeholder={placeholder}
          onChange={(e) => onChange(e.target.value)}
        />
        <p className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
          {field.label && field.label !== field.key && (
            <span className="text-foreground/80">{field.label}</span>
          )}
          {field.help && <span>{field.help}</span>}
          {field.in_vault && (
            <span className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-1.5 py-px text-primary">
              <KeyRound className="h-3 w-3" /> in the vault
            </span>
          )}
        </p>
      </div>
    </div>
  );
}

function plural(n: number, one: string, many: string) {
  return `${n} ${n === 1 ? one : many}`;
}

function DatabaseLine({ db }: { db: DeploymentDatabase }) {
  const access = db["access"] === "read_write" ? "read-write" : "read-only";
  const queries = Array.isArray(db["queries"]) ? (db["queries"] as unknown[]).length : 0;
  const usedBy = db.used_by?.length ? ` · used by ${db.used_by.join(", ")}` : "";
  const database = typeof db["database"] === "string" ? ` ${db["database"] as string}` : "";
  return (
    <li className="rounded-md border border-border bg-muted/20 px-2.5 py-1.5 text-xs">
      <span className="font-mono text-foreground">{db.secret_name || db.name}</span> ·{" "}
      {db.engine_label || db.engine}
      {database} · {access}
      {usedBy} · {plural(queries, "query activity", "query activities")}{" "}
      <span className="text-muted-foreground">
        — the server must reach it; bootstrap checks it on start.
      </span>
    </li>
  );
}

export function DeploySetupForm({
  manifest,
  state,
  onChange,
}: {
  manifest: DeploymentManifest;
  state: SetupState;
  onChange: (next: SetupState) => void;
}) {
  const setEnv = (key: string, value: string) =>
    onChange({ ...state, env: { ...state.env, [key]: value } });
  const fields = manifest.setup ?? [];
  const byGroup = (g: string) => fields.filter((f) => (f.group ?? "worker") === g);
  const databases = manifest.databases ?? [];

  return (
    <div className="space-y-6">
      {GROUPS.map((g) => {
        const rows = byGroup(g.key);
        if (!rows.length && !(g.key === "database" && databases.length)) return null;
        const vaultSwitch =
          (g.key === "tool" || g.key === "database") && rows.some((f) => f.in_vault);
        return (
          <section key={g.key} className="space-y-3">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div>
                <h4 className="text-sm font-semibold">{g.title}</h4>
                <p className="text-xs text-muted-foreground">{g.help}</p>
              </div>
              {vaultSwitch && (
                <label className="flex items-center gap-2 text-xs">
                  <Switch
                    checked={state.useVault}
                    onCheckedChange={(v) => onChange({ ...state, useVault: v })}
                  />
                  Fill blanks from the vault
                </label>
              )}
            </div>
            {g.key === "database" && databases.length > 0 && (
              <ul className="space-y-1">
                {databases.map((db) => (
                  <DatabaseLine key={db.name} db={db} />
                ))}
              </ul>
            )}
            <div className="space-y-3">
              {rows.map((f) => (
                <Field
                  key={f.key}
                  field={f}
                  value={state.env[f.key] ?? ""}
                  onChange={(v) => setEnv(f.key, v)}
                  vaultFills={state.useVault}
                />
              ))}
            </div>
          </section>
        );
      })}

      {manifest.uses_sql_tools && (
        <section className="space-y-3">
          <div>
            <h4 className="text-sm font-semibold">SQL database</h4>
            <p className="text-xs text-muted-foreground">Where the SQL tools run their queries.</p>
          </div>
          <RadioGroup
            value={state.sqlMode}
            onValueChange={(v) =>
              onChange({ ...state, sqlMode: v === "external" ? "external" : "container" })
            }
            className="gap-2"
          >
            <label className="flex items-center gap-2 text-sm">
              <RadioGroupItem value="container" /> A database container in the package
            </label>
            <label className="flex items-center gap-2 text-sm">
              <RadioGroupItem value="external" /> An existing database
            </label>
          </RadioGroup>
          {state.sqlMode === "external" ? (
            <Input
              value={state.sqlUrl}
              type="password"
              autoComplete="off"
              placeholder="postgresql://user:password@host:5432/db"
              onChange={(e) => onChange({ ...state, sqlUrl: e.target.value })}
            />
          ) : (
            <Textarea
              rows={4}
              value={state.seedSql}
              placeholder="Optional SQL to seed the container on first start"
              className="font-mono text-xs"
              onChange={(e) => onChange({ ...state, seedSql: e.target.value })}
            />
          )}
        </section>
      )}

      {!fields.length && !manifest.uses_sql_tools && (
        <p className="text-sm text-muted-foreground">
          This workflow needs no setup beyond the worker defaults.
        </p>
      )}
    </div>
  );
}
