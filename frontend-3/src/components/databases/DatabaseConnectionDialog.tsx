/**
 * The "Connect a database" form, used on the Databases page and from a build's prerequisites
 * question. Test a connection, see its tables, choose access and allowed tables, and save. The
 * password goes once to POST /databases and lives, with the URL, in the vault as <NAME>_URL.
 * Testing stores nothing, so builders without vault.manage can test; only saving needs it.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Eye, EyeOff, Loader2, XCircle } from "lucide-react";
import { toast } from "sonner";

import { isAxiosError } from "axios";
import { errorMessage } from "@/api/client";
import {
  databasesApi,
  type DatabaseAccess,
  type DatabaseConnection,
  type DatabaseEngine,
  type DatabaseForm,
  type DatabaseTestResult,
} from "@/api/databases";
import { QK } from "@/api/queryKeys";
import { vaultToken } from "@/api/vault";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { cn } from "@/lib/utils";

export interface DatabasePreset {
  name?: string | undefined;
  label?: string | undefined;
  description?: string | undefined;
  engine?: DatabaseEngine | undefined;
  access?: DatabaseAccess | undefined;
  tables?: string[] | undefined;
  origin?: "settings" | "build" | undefined;
  originRef?: string | undefined;
}

export const NAME_RE = /^[A-Z][A-Z0-9_]{1,40}$/;

/** Matches the backend's `store.normalise_name`. */
export function normaliseConnectionName(text: string): string {
  let n = text
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  n = n.replace(/_(DATABASE_URL|URL|CONNECTION|CONN)$/, "");
  if (n && !/^[A-Z]/.test(n)) n = `DB_${n}`;
  return n.slice(0, 40);
}

export function DatabaseConnectionDialog({
  open,
  onOpenChange,
  preset,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  preset?: DatabasePreset | undefined;
  onSaved?: ((connection: DatabaseConnection) => void) | undefined;
}) {
  const qc = useQueryClient();
  const overview = useQuery({
    queryKey: QK.databases(),
    queryFn: databasesApi.overview,
    enabled: open,
  });
  const [name, setName] = useState("");
  const [label, setLabel] = useState("");
  const [description, setDescription] = useState("");
  const [mode, setMode] = useState<"parts" | "url">("parts");
  const [engine, setEngine] = useState<DatabaseEngine>("postgresql");
  const [url, setUrl] = useState("");
  const [host, setHost] = useState("");
  const [port, setPort] = useState("");
  const [database, setDatabase] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [sslMode, setSslMode] = useState("");
  const [schema, setSchema] = useState("");
  const [access, setAccess] = useState<DatabaseAccess>("read_only");
  const [tables, setTables] = useState<string[]>([]);
  const [saveUntested, setSaveUntested] = useState(false);
  const [test, setTest] = useState<DatabaseTestResult | null>(null);
  const [token, setToken] = useState("");
  const [needToken, setNeedToken] = useState(false);

  useEffect(() => {
    if (!open) return;
    setName(normaliseConnectionName(preset?.name ?? ""));
    setLabel(preset?.label ?? "");
    setDescription(preset?.description ?? "");
    setMode("parts");
    setEngine(preset?.engine ?? "postgresql");
    setUrl("");
    setHost("");
    setPort("");
    setDatabase("");
    setUsername("");
    setPassword("");
    setSslMode("");
    setSchema("");
    setAccess(preset?.access ?? "read_only");
    setTables([]);
    setSaveUntested(false);
    setTest(null);
    setToken(vaultToken.get());
    setNeedToken(false);
  }, [open, preset]);

  const info = overview.data?.engines.find((x) => x.engine === engine);
  const sqlite = engine === "sqlite";

  const form = (): DatabaseForm => {
    const f: DatabaseForm = { name, engine, access, origin: preset?.origin ?? "settings" };
    if (preset?.originRef) f.origin_ref = preset.originRef;
    if (mode === "url") f.url = url.trim();
    else if (sqlite) f.database = database.trim();
    else {
      f.host = host.trim();
      if (port.trim()) f.port = port.trim();
      f.database = database.trim();
      f.username = username.trim();
      if (password) f.password = password;
      if (sslMode) f.ssl_mode = sslMode;
    }
    if (label.trim()) f.label = label.trim();
    if (description.trim()) f.description = description.trim();
    if (schema.trim()) f.schema_name = schema.trim();
    if (tables.length) f.allowed_tables = tables;
    if (saveUntested) f.save_untested = true;
    return f;
  };

  const runTest = useMutation({
    mutationFn: () => databasesApi.test(form()),
    onSuccess: (r) => {
      setTest(r);
      if (r.ok && !tables.length && preset?.tables?.length)
        setTables(preset.tables.filter((t) => r.tables.includes(t)));
    },
    onError: (e) => setTest({ ok: false, error: errorMessage(e), latency_ms: 0, tables: [] }),
  });

  const save = useMutation({
    mutationFn: () => {
      if (token) vaultToken.set(token);
      return databasesApi.create(form());
    },
    onSuccess: (c) => {
      setPassword("");
      toast.success(`${c.name} connected — ${c.table_count} table(s) found.`);
      void qc.invalidateQueries({ queryKey: QK.databases() });
      void qc.invalidateQueries({ queryKey: QK.vault() });
      onSaved?.(c);
      onOpenChange(false);
    },
    onError: (e) => {
      if (isAxiosError(e) && e.response?.status === 401) {
        setNeedToken(true);
        toast.error("Saving a connection writes the vault — enter the vault admin token.");
        return;
      }
      toast.error(errorMessage(e));
    },
  });

  const filled =
    mode === "url"
      ? url.includes("://")
      : sqlite
        ? !!database.trim()
        : !!host.trim() && !!database.trim();
  const vaultOn = overview.data?.vault_enabled ?? true;
  const canSave =
    filled && NAME_RE.test(name) && (test?.ok || saveUntested) && !save.isPending && vaultOn;
  const sslModes = useMemo(() => overview.data?.ssl_modes ?? [], [overview.data]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="custom-scrollbar max-h-[92vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Connect a database</DialogTitle>
          <DialogDescription>
            The URL and password are kept in the vault as{" "}
            <span className="font-mono">{name || "NAME"}_URL</span>; they are never shown again.
          </DialogDescription>
        </DialogHeader>

        {!vaultOn && (
          <p className="rounded-md bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
            The vault is switched off (Settings → Vault), so a connection cannot be saved.
          </p>
        )}

        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Connection name</Label>
              <Input
                value={name}
                placeholder="CLAIMS_DB"
                className="font-mono"
                onChange={(e) => setName(normaliseConnectionName(e.target.value))}
              />
              {name && !NAME_RE.test(name) && (
                <p className="text-[11px] text-red-300">Capital letters, digits, underscores.</p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label>Label</Label>
              <Input value={label} onChange={(e) => setLabel(e.target.value)} />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label>Description</Label>
            <Input value={description} onChange={(e) => setDescription(e.target.value)} />
          </div>

          <ToggleGroup
            type="single"
            variant="outline"
            value={mode}
            onValueChange={(v) => v && setMode(v as "parts" | "url")}
          >
            <ToggleGroupItem value="parts">Fill in the details</ToggleGroupItem>
            <ToggleGroupItem value="url">Paste a connection URL</ToggleGroupItem>
          </ToggleGroup>

          <div className="space-y-1.5">
            <Label>Engine</Label>
            <Select value={engine} onValueChange={(v) => setEngine(v as DatabaseEngine)}>
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {(
                  (overview.data?.engines ?? [
                    { engine: "postgresql", label: "PostgreSQL" },
                  ]) as Array<{ engine: string; label: string }>
                ).map((x) => (
                  <SelectItem key={x.engine} value={x.engine}>
                    {x.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {info && !info.driver_installed && (
              <p className="flex items-start gap-1 text-[11px] text-amber-300">
                <AlertTriangle className="mt-px h-3 w-3 shrink-0" /> The {info.label} driver is not
                installed on this server — pip install {info.pip}. You can still save it untested
                for a deployment that has it.
              </p>
            )}
          </div>

          {mode === "url" ? (
            <Input
              type="password"
              autoComplete="off"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="postgresql://user:password@host:5432/db"
            />
          ) : sqlite ? (
            <div className="space-y-1.5">
              <Label>File path</Label>
              <Input
                value={database}
                onChange={(e) => setDatabase(e.target.value)}
                placeholder="/data/app.db"
              />
            </div>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label>Host</Label>
                <Input value={host} onChange={(e) => setHost(e.target.value)} />
              </div>
              <div className="space-y-1.5">
                <Label>Port</Label>
                <Input
                  value={port}
                  onChange={(e) => setPort(e.target.value)}
                  placeholder={info?.default_port ? String(info.default_port) : ""}
                />
              </div>
              <div className="space-y-1.5">
                <Label>Database</Label>
                <Input value={database} onChange={(e) => setDatabase(e.target.value)} />
              </div>
              <div className="space-y-1.5">
                <Label>Username</Label>
                <Input
                  value={username}
                  autoComplete="off"
                  onChange={(e) => setUsername(e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label>Password</Label>
                <div className="relative">
                  <Input
                    type={showPw ? "text" : "password"}
                    autoComplete="new-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className="pr-9"
                  />
                  <button
                    type="button"
                    className="absolute top-1/2 right-2 -translate-y-1/2 text-muted-foreground"
                    onClick={() => setShowPw((s) => !s)}
                    aria-label={showPw ? "Hide" : "Show"}
                  >
                    {showPw ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
              </div>
              <div className="space-y-1.5">
                <Label>SSL mode</Label>
                <Select
                  value={sslMode || "__default"}
                  onValueChange={(v) => setSslMode(v === "__default" ? "" : v)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__default">Driver default</SelectItem>
                    {sslModes.map((m) => (
                      <SelectItem key={m} value={m}>
                        {m}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
          )}
          {!sqlite && (
            <div className="space-y-1.5">
              <Label>Schema</Label>
              <Input
                value={schema}
                onChange={(e) => setSchema(e.target.value)}
                placeholder={engine === "mssql" ? "dbo" : "public"}
              />
            </div>
          )}

          <div className="space-y-1.5">
            <Label>Access</Label>
            <ToggleGroup
              type="single"
              variant="outline"
              value={access}
              onValueChange={(v) => v && setAccess(v as DatabaseAccess)}
            >
              <ToggleGroupItem value="read_only">Read-only</ToggleGroupItem>
              <ToggleGroupItem value="read_write">Read and write</ToggleGroupItem>
            </ToggleGroup>
            {access === "read_write" && (
              <p className="text-[11px] text-muted-foreground">
                INSERT, UPDATE and DELETE may run; never schema changes.
              </p>
            )}
            {preset?.access === "read_write" && access === "read_only" && (
              <p className="text-[11px] text-amber-300">
                This build needs to change data — it needs read-write.
              </p>
            )}
          </div>

          <div className="space-y-2 rounded-lg border border-border p-3">
            <div className="flex items-center justify-between gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => runTest.mutate()}
                disabled={!filled || runTest.isPending}
              >
                {runTest.isPending && <Loader2 className="animate-spin" />} Test connection
              </Button>
              {test && (
                <span
                  className={cn(
                    "flex items-center gap-1 text-xs",
                    test.ok ? "text-emerald-300" : "text-red-300",
                  )}
                >
                  {test.ok ? (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  ) : (
                    <XCircle className="h-3.5 w-3.5" />
                  )}
                  {test.ok
                    ? `Connected in ${test.latency_ms} ms${test.server_version ? ` · ${test.server_version}` : ""}`
                    : test.error}
                </span>
              )}
            </div>
            {test?.ok && test.tables.length > 0 && (
              <div className="space-y-1">
                <p className="text-[11px] text-muted-foreground">
                  Allowed tables (none chosen = all)
                </p>
                <div className="flex flex-wrap gap-1">
                  {test.tables.map((t) => {
                    const on = tables.includes(t);
                    return (
                      <button
                        key={t}
                        type="button"
                        onClick={() =>
                          setTables((x) => (on ? x.filter((y) => y !== t) : [...x, t]))
                        }
                        className={cn(
                          "rounded-full border px-2 py-px font-mono text-[11px]",
                          on
                            ? "border-primary bg-primary/15 text-primary"
                            : "border-border text-muted-foreground",
                        )}
                      >
                        {t}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
            <label className="flex items-center gap-2 text-xs">
              <Switch checked={saveUntested} onCheckedChange={setSaveUntested} />
              Save it anyway — only the deployed worker can reach this database.
            </label>
          </div>

          {(needToken || overview.data?.admin_token_required) && (
            <div className="space-y-1.5">
              <Label>Vault admin token</Label>
              <Input
                type="password"
                autoComplete="off"
                value={token}
                onChange={(e) => setToken(e.target.value)}
              />
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} disabled={!canSave}>
            {save.isPending && <Loader2 className="animate-spin" />} Save connection
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
