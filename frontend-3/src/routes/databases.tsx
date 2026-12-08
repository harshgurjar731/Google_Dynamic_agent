/**
 * `/databases`: the user's own database connections, their tables, the query activities workflow
 * steps run on them, and a read-only preview box. The preview is read-only whatever the
 * connection's access (enforced by the backend); editing a query's SQL bumps its version and is
 * checked again on the backend.
 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { Database, Loader2, Play, Plus, RefreshCw, Save, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import {
  databasesApi,
  type DatabaseAccess,
  type DatabaseConnection,
  type DatabasePreview,
  type DatabaseQueryActivity,
} from "@/api/databases";
import { QK } from "@/api/queryKeys";
import { DatabaseConnectionDialog } from "@/components/databases/DatabaseConnectionDialog";
import { CodeBlock } from "@/components/shared/CodeBlock";
import { PageHeader } from "@/components/shared/PageHeader";
import { SectionCard } from "@/components/shared/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useAllowed } from "@/lib/policy";
import { formatRelative } from "@/lib/status";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/databases")({
  head: () => ({ meta: [{ title: "Databases — Agentic AI Design Patterns" }] }),
  component: DatabasesPage,
});

const STATUS_TONE: Record<string, string> = {
  ok: "border-emerald-500/30 text-emerald-300",
  failed: "border-red-500/30 text-red-300",
  untested: "border-border text-muted-foreground",
};

function PreviewPanel({ connection }: { connection: DatabaseConnection }) {
  const [sql, setSql] = useState("");
  const [result, setResult] = useState<DatabasePreview | null>(null);
  const run = useMutation({
    mutationFn: () => databasesApi.preview(connection.name, sql),
    onSuccess: setResult,
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <SectionCard title="Preview" description="Always read-only, at most 50 rows.">
      <Textarea
        value={sql}
        onChange={(e) => setSql(e.target.value)}
        placeholder="SELECT * FROM claims ORDER BY id DESC LIMIT 10"
        className="min-h-[80px] font-mono text-xs"
        spellCheck={false}
      />
      <Button
        size="sm"
        className="mt-2"
        disabled={!sql.trim() || run.isPending}
        onClick={() => run.mutate()}
      >
        {run.isPending ? <Loader2 className="animate-spin" /> : <Play />} Run
      </Button>
      {result && (
        <div className="mt-3 max-h-80 overflow-auto rounded-md border border-border">
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-muted">
              <tr>
                {result.columns.map((c) => (
                  <th key={c} className="px-2 py-1 text-left font-mono font-medium">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {result.rows.map((row, i) => (
                <tr key={i} className="border-t border-border/50">
                  {result.columns.map((c) => (
                    <td key={c} className="px-2 py-1 font-mono">
                      {row[c] === null || row[c] === undefined ? (
                        <span className="text-muted-foreground">null</span>
                      ) : typeof row[c] === "object" ? (
                        JSON.stringify(row[c])
                      ) : (
                        String(row[c])
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="border-t border-border px-2 py-1 text-[11px] text-muted-foreground">
            {result.row_count} row{result.row_count === 1 ? "" : "s"}
            {result.truncated ? " (truncated)" : ""}
          </p>
        </div>
      )}
    </SectionCard>
  );
}

function QueryRow({ query, canWrite }: { query: DatabaseQueryActivity; canWrite: boolean }) {
  const qc = useQueryClient();
  const [sql, setSql] = useState(query.sql);
  useEffect(() => setSql(query.sql), [query.sql]);
  const save = useMutation({
    mutationFn: () => databasesApi.updateQuery(query.name, { sql }),
    onSuccess: async (q) => {
      toast.success(`${q.name} saved — version ${q.version}.`);
      await qc.invalidateQueries({ queryKey: QK.databases() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm font-medium">{query.name}</span>
        <Badge variant="outline">{query.mode}</Badge>
        <Badge variant="outline">
          returns {query.returns === "one" ? "one record" : "records"}
        </Badge>
        <span className="text-[11px] text-muted-foreground">v{query.version}</span>
        {query.workflow_name && (
          <span className="text-[11px] text-muted-foreground">in {query.workflow_name}</span>
        )}
      </div>
      {query.description && <p className="text-xs text-muted-foreground">{query.description}</p>}
      {Object.keys(query.param_map ?? {}).length > 0 && (
        <p className="font-mono text-[11px] text-muted-foreground">
          {Object.entries(query.param_map)
            .map(([k, v]) => `:${k} ← ${v}`)
            .join("  ·  ")}
        </p>
      )}
      <Textarea
        value={sql}
        onChange={(e) => setSql(e.target.value)}
        readOnly={!canWrite}
        className="min-h-[70px] font-mono text-xs"
        spellCheck={false}
      />
      {canWrite && sql !== query.sql && (
        <Button size="sm" disabled={save.isPending} onClick={() => save.mutate()}>
          <Save /> Save SQL
        </Button>
      )}
    </li>
  );
}

function ConnectionDetail({ name, canWrite }: { name: string; canWrite: boolean }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: QK.database(name), queryFn: () => databasesApi.get(name) });
  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: QK.databases() }),
      qc.invalidateQueries({ queryKey: QK.database(name) }),
    ]);
  const retest = useMutation({
    mutationFn: () => databasesApi.retest(name),
    onSuccess: async (c) => {
      if (c.status === "ok") toast.success(`${c.name} connected — ${c.table_count} table(s).`);
      else toast.error(c.last_error ?? `${c.name} could not connect.`);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const access = useMutation({
    mutationFn: (a: DatabaseAccess) => databasesApi.update(name, { access: a }),
    onSuccess: refresh,
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => databasesApi.remove(name),
    onSuccess: async () => {
      toast.success(
        `${name} removed${q.data?.secret_name ? `, and its vault entry ${q.data.secret_name}` : ""}.`,
      );
      await qc.invalidateQueries({ queryKey: QK.databases() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (q.isLoading) return <Skeleton className="h-64" />;
  if (!q.data) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const c = q.data;
  return (
    <div className="space-y-4">
      <SectionCard
        icon={Database}
        title={c.label || c.name}
        description={c.description || undefined}
        actions={
          canWrite && (
            <div className="flex gap-1.5">
              <Button
                size="sm"
                variant="outline"
                disabled={retest.isPending}
                onClick={() => retest.mutate()}
              >
                {retest.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Test again
              </Button>
              <Button
                size="sm"
                variant="outline"
                className="text-red-400"
                disabled={remove.isPending}
                onClick={() => {
                  if (
                    window.confirm(
                      `Remove ${c.name}? Its vault entry goes too, and the agents and workflow steps that use it fail until it is connected again.`,
                    )
                  )
                    remove.mutate();
                }}
              >
                <Trash2 /> Remove
              </Button>
            </div>
          )
        }
      >
        <dl className="grid grid-cols-[8rem_1fr] gap-y-1.5 text-sm">
          <dt className="text-muted-foreground">Engine</dt>
          <dd>
            {c.engine_label}
            {!c.driver_installed && (
              <span className="ml-2 text-xs text-amber-400">driver not installed</span>
            )}
          </dd>
          <dt className="text-muted-foreground">Host</dt>
          <dd className="font-mono text-xs">
            {c.engine === "sqlite" ? c.database : `${c.host}${c.port ? `:${c.port}` : ""}`}
          </dd>
          {c.engine !== "sqlite" && (
            <>
              <dt className="text-muted-foreground">Database</dt>
              <dd className="font-mono text-xs">
                {c.database}
                {c.schema_name ? ` · schema ${c.schema_name}` : ""}
              </dd>
              <dt className="text-muted-foreground">User</dt>
              <dd className="font-mono text-xs">{c.username || "—"}</dd>
            </>
          )}
          <dt className="text-muted-foreground">Access</dt>
          <dd>
            {canWrite ? (
              <Select value={c.access} onValueChange={(v) => access.mutate(v as DatabaseAccess)}>
                <SelectTrigger className="h-7 w-40 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="read_only">Read-only</SelectItem>
                  <SelectItem value="read_write">Read and write</SelectItem>
                </SelectContent>
              </Select>
            ) : c.access === "read_only" ? (
              "Read-only"
            ) : (
              "Read and write"
            )}
          </dd>
          <dt className="text-muted-foreground">Vault entry</dt>
          <dd className="font-mono text-xs">{c.secret_name ?? "—"}</dd>
          <dt className="text-muted-foreground">Last test</dt>
          <dd>
            <Badge variant="outline" className={STATUS_TONE[c.status]}>
              {c.status}
            </Badge>{" "}
            <span className="text-xs text-muted-foreground">
              {c.last_tested_at ? formatRelative(c.last_tested_at) : "never"}
            </span>
            {c.last_error && (
              <p className="mt-1 text-xs break-words text-red-400">{c.last_error}</p>
            )}
          </dd>
        </dl>
      </SectionCard>

      <SectionCard title={`Tables (${c.table_count})`}>
        {(c.schema ?? []).length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {c.tables.length ? c.tables.join(", ") : "No tables read yet."}
          </p>
        ) : (
          <div className="space-y-2">
            {(c.schema ?? []).map((t) => (
              <details key={t.name} className="rounded-md border border-border px-3 py-1.5">
                <summary className="cursor-pointer font-mono text-sm">
                  {t.name}{" "}
                  <span className="text-xs text-muted-foreground">
                    ({t.columns.length} columns)
                  </span>
                </summary>
                {t.error && <p className="text-xs text-red-400">{t.error}</p>}
                <ul className="mt-1 grid gap-x-4 font-mono text-xs sm:grid-cols-2">
                  {t.columns.map((col) => (
                    <li key={col.name}>
                      {col.name}{" "}
                      <span className="text-muted-foreground">
                        {col.type}
                        {col.nullable ? "?" : ""}
                      </span>
                    </li>
                  ))}
                </ul>
              </details>
            ))}
          </div>
        )}
      </SectionCard>

      <PreviewPanel connection={c} />

      <SectionCard
        title="Query activities"
        description="Each workflow step runs one saved, tested SQL statement."
      >
        {(c.queries ?? []).length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No workflow step queries this database yet.
          </p>
        ) : (
          <ul className="divide-y divide-border">
            {(c.queries ?? []).map((qa) => (
              <QueryRow key={qa.id} query={qa} canWrite={canWrite} />
            ))}
          </ul>
        )}
      </SectionCard>
      {c.test?.schema_error && <CodeBlock code={c.test.schema_error} />}
    </div>
  );
}

function DatabasesPage() {
  const allowed = useAllowed();
  const canCreate = allowed("POST", "/api/databases");
  const canWrite = allowed("PATCH", "/api/databases/x");
  const q = useQuery({ queryKey: QK.databases(), queryFn: databasesApi.overview });
  const [selected, setSelected] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const list = q.data?.connections ?? [];
  const current =
    selected && list.some((c) => c.name === selected) ? selected : (list[0]?.name ?? null);

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Integrations"
        title="Databases"
        description="Your own databases, connected once. Agents query them with the database tools; workflow steps run one saved, tested SQL statement each. Passwords are kept in the vault, and a read-only connection never runs anything but SELECT."
        actions={
          canCreate && (
            <Button onClick={() => setOpen(true)}>
              <Plus /> Connect a database
            </Button>
          )
        }
      />
      {q.isLoading ? (
        <Skeleton className="h-64" />
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : list.length === 0 ? (
        <EmptyState
          icon={<Database />}
          title="No database connected yet"
          description="Connect one here, or when a workflow or agent you are building asks for it."
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[280px_1fr]">
          <ul className="space-y-1.5 self-start">
            {list.map((c) => (
              <li key={c.id}>
                <button
                  type="button"
                  onClick={() => setSelected(c.name)}
                  className={cn(
                    "w-full rounded-lg border px-3 py-2 text-left transition-colors",
                    c.name === current
                      ? "border-primary/50 bg-primary/5"
                      : "border-border hover:bg-muted/40",
                  )}
                >
                  <p className="flex items-center gap-2 text-sm font-medium">
                    <span
                      className={cn(
                        "h-2 w-2 rounded-full",
                        c.status === "ok"
                          ? "bg-emerald-400"
                          : c.status === "failed"
                            ? "bg-red-400"
                            : "bg-slate-400",
                      )}
                    />
                    <span className="truncate font-mono">{c.name}</span>
                  </p>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    {c.engine_label} · {c.table_count} table{c.table_count === 1 ? "" : "s"}
                  </p>
                </button>
              </li>
            ))}
          </ul>
          {current && <ConnectionDetail key={current} name={current} canWrite={canWrite} />}
        </div>
      )}
      <DatabaseConnectionDialog
        open={open}
        onOpenChange={setOpen}
        onSaved={(c) => setSelected(c.name)}
      />
    </div>
  );
}
