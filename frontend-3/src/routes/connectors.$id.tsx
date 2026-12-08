/**
 * `/connectors/$id`: one connector — its tools (with a test call), authentication (OAuth sign-in
 * link), credentials (create from typed values or vault entries, delete) and activation per scope.
 * Vault values are resolved on the server, so a credential never passes through the browser.
 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import {
  ChevronLeft,
  ExternalLink,
  KeyRound,
  Loader2,
  Play,
  Plus,
  Power,
  Trash2,
  Wrench,
} from "lucide-react";
import { toast } from "sonner";

import { connectorsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { vaultApi } from "@/api/vault";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import { CodeBlock } from "@/components/shared/CodeBlock";
import { PageHeader } from "@/components/shared/PageHeader";
import { SectionCard } from "@/components/shared/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { useAllowed } from "@/lib/policy";
import type { Connector, ConnectorScope, ConnectorTool } from "@/types";

export const Route = createFileRoute("/connectors/$id")({
  head: () => ({ meta: [{ title: "Connector — Agentic AI Design Patterns" }] }),
  component: ConnectorsIdPage,
});

const SCOPES: Array<{ value: ConnectorScope; label: string }> = [
  { value: "user", label: "Just me" },
  { value: "workspace", label: "This workspace" },
  { value: "organization", label: "Everyone" },
];

function ScopeSelect({
  value,
  onChange,
}: {
  value: ConnectorScope;
  onChange: (s: ConnectorScope) => void;
}) {
  return (
    <Select value={value} onValueChange={(v) => onChange(v as ConnectorScope)}>
      <SelectTrigger className="h-8 w-40 text-xs">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {SCOPES.map((s) => (
          <SelectItem key={s.value} value={s.value}>
            {s.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function ToolRow({
  connectorId,
  tool,
  credentialsName,
}: {
  connectorId: string;
  tool: ConnectorTool;
  credentialsName: string;
}) {
  const [open, setOpen] = useState(false);
  const [args, setArgs] = useState("{}");
  const [output, setOutput] = useState<unknown>(undefined);
  const call = useMutation({
    mutationFn: () => {
      let parsed: Record<string, unknown>;
      try {
        parsed = JSON.parse(args || "{}") as Record<string, unknown>;
      } catch {
        throw new Error("The arguments are not valid JSON.");
      }
      return connectorsApi.callTool(connectorId, tool.name, parsed, credentialsName || null);
    },
    onSuccess: (r) => setOutput(r.output ?? r.result),
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <li className="py-2">
      <div className="flex items-start gap-2">
        <Wrench className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        <div className="min-w-0 flex-1">
          <p className="font-mono text-sm">
            {tool.name}
            {tool.requires_confirmation && (
              <Badge variant="outline" className="ml-2 text-[10px]">
                asks first
              </Badge>
            )}
          </p>
          {tool.description && <p className="text-xs text-muted-foreground">{tool.description}</p>}
        </div>
        <Button size="sm" variant="ghost" className="h-7" onClick={() => setOpen((o) => !o)}>
          <Play /> Try
        </Button>
      </div>
      {open && (
        <div className="mt-2 space-y-2 pl-6">
          {tool.input_schema && (
            <details className="text-xs">
              <summary className="cursor-pointer text-muted-foreground">Input schema</summary>
              <CodeBlock code={JSON.stringify(tool.input_schema, null, 2)} maxHeight={200} />
            </details>
          )}
          <Textarea
            value={args}
            onChange={(e) => setArgs(e.target.value)}
            className="min-h-[70px] font-mono text-xs"
          />
          <Button size="sm" disabled={call.isPending} onClick={() => call.mutate()}>
            {call.isPending ? <Loader2 className="animate-spin" /> : <Play />} Call
          </Button>
          {output !== undefined && (
            <CodeBlock
              code={typeof output === "string" ? output : JSON.stringify(output, null, 2)}
              maxHeight={300}
            />
          )}
        </div>
      )}
    </li>
  );
}

function ToolsSection({
  connector,
  credentialsName,
}: {
  connector: Connector;
  credentialsName: string;
}) {
  const tools = useQuery({
    queryKey: QK.connectorTools(connector.id, credentialsName),
    queryFn: () => connectorsApi.tools(connector.id, credentialsName),
  });
  return (
    <SectionCard
      icon={Wrench}
      title="Tools"
      description="What agents can call through this connector. Try one with your credentials."
    >
      {tools.isLoading ? (
        <Skeleton className="h-24" />
      ) : tools.error ? (
        <ErrorState
          error={tools.error}
          title="Could not list the tools"
          onRetry={() => void tools.refetch()}
        />
      ) : (tools.data ?? []).length === 0 ? (
        <p className="text-sm text-muted-foreground">
          The server offers no tools (it may need credentials first).
        </p>
      ) : (
        <ul className="divide-y divide-border">
          {(tools.data ?? []).map((t) => (
            <ToolRow
              key={t.name}
              connectorId={connector.id}
              tool={t}
              credentialsName={credentialsName}
            />
          ))}
        </ul>
      )}
    </SectionCard>
  );
}

function AuthenticationSection({ connector }: { connector: Connector }) {
  const methods = useQuery({
    queryKey: ["connectors", connector.id, "auth"],
    queryFn: () => connectorsApi.authentication(connector.id),
  });
  const [scope, setScope] = useState<ConnectorScope>("user");
  const [name, setName] = useState("default");
  const oauth = (methods.data?.methods ?? []).some((m) => m.toLowerCase().includes("oauth"));
  const start = useMutation({
    mutationFn: () =>
      connectorsApi.authUrl(connector.id, {
        credentials_name: name || "default",
        scope,
        redirect_after: typeof window !== "undefined" ? window.location.href : "",
      }),
    onSuccess: (r) => {
      if (r.auth_url) window.open(r.auth_url, "_blank", "noopener");
      else toast.error("The connector did not return a sign-in link.");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <SectionCard icon={KeyRound} title="Authentication">
      {methods.isLoading ? (
        <Skeleton className="h-10" />
      ) : (
        <div className="space-y-3 text-sm">
          <p>
            Method:{" "}
            {(methods.data?.methods ?? ["none"]).map((m) => (
              <Badge key={m} variant="outline" className="mr-1">
                {m}
              </Badge>
            ))}
          </p>
          {oauth && (
            <div className="flex flex-wrap items-end gap-2">
              <div className="space-y-1">
                <Label className="text-xs">Credentials name</Label>
                <Input
                  className="h-8 w-40"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label className="text-xs">For</Label>
                <ScopeSelect value={scope} onChange={setScope} />
              </div>
              <Button size="sm" disabled={start.isPending} onClick={() => start.mutate()}>
                {start.isPending ? <Loader2 className="animate-spin" /> : <ExternalLink />} Sign in
                with the provider
              </Button>
            </div>
          )}
          {oauth && (
            <p className="text-xs text-muted-foreground">
              The sign-in link lasts about 10 minutes.
            </p>
          )}
        </div>
      )}
    </SectionCard>
  );
}

interface FieldRow {
  key: string;
  value: string;
  vault: string;
}

function CredentialsSection({ connector, canWrite }: { connector: Connector; canWrite: boolean }) {
  const qc = useQueryClient();
  const [scope, setScope] = useState<ConnectorScope>("user");
  const key = QK.connectorCredentials(connector.id, scope);
  const creds = useQuery({
    queryKey: key,
    queryFn: () => connectorsApi.credentials(connector.id, scope),
  });
  const vault = useQuery({
    queryKey: ["vault"],
    queryFn: vaultApi.overview,
    enabled: canWrite,
    staleTime: 30_000,
  });
  const [name, setName] = useState("default");
  const [isDefault, setIsDefault] = useState(true);
  const [rows, setRows] = useState<FieldRow[]>([{ key: "", value: "", vault: "" }]);

  const save = useMutation({
    mutationFn: () => {
      const credentials: Record<string, string> = {};
      const vault_fields: Record<string, string> = {};
      for (const r of rows) {
        if (!r.key.trim()) continue;
        if (r.vault) vault_fields[r.key.trim()] = r.vault;
        else credentials[r.key.trim()] = r.value;
      }
      return connectorsApi.saveCredentials(
        connector.id,
        { name: name.trim() || "default", credentials, is_default: isDefault, vault_fields },
        scope,
      );
    },
    onSuccess: async () => {
      toast.success("Credentials saved.");
      setRows([{ key: "", value: "", vault: "" }]);
      await qc.invalidateQueries({ queryKey: key });
      await qc.invalidateQueries({ queryKey: ["connectors", connector.id, "tools"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (credName: string) =>
      connectorsApi.deleteCredentials(connector.id, credName, scope),
    onSuccess: async () => {
      toast.success("Credentials deleted.");
      await qc.invalidateQueries({ queryKey: key });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const secrets = (vault.data?.secrets ?? []).filter((s) => s.has_value && !s.disabled);
  const set = (i: number, patch: Partial<FieldRow>) =>
    setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  return (
    <SectionCard
      icon={KeyRound}
      title="Credentials"
      description="Stored with the connector registry. Values picked from the vault are read on the server."
      actions={<ScopeSelect value={scope} onChange={setScope} />}
    >
      {creds.isLoading ? (
        <Skeleton className="h-16" />
      ) : creds.error ? (
        <ErrorState error={creds.error} onRetry={() => void creds.refetch()} />
      ) : (creds.data?.credentials ?? []).length === 0 ? (
        <p className="text-sm text-muted-foreground">No credentials at this scope.</p>
      ) : (
        <ul className="divide-y divide-border">
          {(creds.data?.credentials ?? []).map((c) => (
            <li key={c.name} className="flex items-center gap-2 py-2 text-sm">
              <span className="font-mono">{c.name}</span>
              {c.is_default && <Badge variant="outline">default</Badge>}
              {canWrite && (
                <Button
                  size="sm"
                  variant="ghost"
                  className="ml-auto h-7 text-red-400"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(c.name)}
                >
                  <Trash2 /> Delete
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {canWrite && (
        <div className="mt-4 space-y-2 border-t border-border pt-4">
          <div className="flex flex-wrap items-end gap-3">
            <div className="space-y-1">
              <Label className="text-xs">Name</Label>
              <Input className="h-8 w-40" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <label className="flex items-center gap-2 pb-1.5 text-xs">
              <Checkbox checked={isDefault} onCheckedChange={(c) => setIsDefault(c === true)} /> Use
              by default
            </label>
          </div>
          {rows.map((r, i) => (
            <div key={i} className="flex flex-wrap items-center gap-2">
              <Input
                className="h-8 w-44 font-mono text-xs"
                placeholder="field, e.g. api_key"
                value={r.key}
                onChange={(e) => set(i, { key: e.target.value })}
              />
              <Select
                value={r.vault || "__typed__"}
                onValueChange={(v) => set(i, { vault: v === "__typed__" ? "" : v })}
              >
                <SelectTrigger className="h-8 w-48 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__typed__">Type the value</SelectItem>
                  {secrets.map((s) => (
                    <SelectItem key={s.id} value={s.name}>
                      Vault: {s.label || s.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {!r.vault && (
                <Input
                  className="h-8 min-w-48 flex-1"
                  type="password"
                  autoComplete="off"
                  value={r.value}
                  onChange={(e) => set(i, { value: e.target.value })}
                />
              )}
              <Button
                size="icon"
                variant="ghost"
                className="h-8 w-8"
                aria-label="Remove field"
                onClick={() => setRows((rs) => rs.filter((_, j) => j !== i))}
              >
                <Trash2 />
              </Button>
            </div>
          ))}
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => setRows((rs) => [...rs, { key: "", value: "", vault: "" }])}
            >
              <Plus /> Field
            </Button>
            <Button
              size="sm"
              disabled={save.isPending || !rows.some((r) => r.key.trim())}
              onClick={() => save.mutate()}
            >
              {save.isPending && <Loader2 className="animate-spin" />} Save credentials
            </Button>
          </div>
        </div>
      )}
    </SectionCard>
  );
}

function ActivationSection({
  connector,
  credentialsName,
}: {
  connector: Connector;
  credentialsName: string;
}) {
  const [scope, setScope] = useState<ConnectorScope>("organization");
  const [active, setActive] = useState(connector.active ?? true);
  const [confirmTools, setConfirmTools] = useState<string[]>([]);
  useEffect(() => setActive(connector.active ?? true), [connector.active]);
  const tools = useQuery({
    queryKey: QK.connectorTools(connector.id, credentialsName),
    queryFn: () => connectorsApi.tools(connector.id, credentialsName),
  });
  const save = useMutation({
    mutationFn: () =>
      connectorsApi.activation(
        connector.id,
        { active, ...(confirmTools.length ? { requires_confirmation: confirmTools } : {}) },
        scope,
      ),
    onSuccess: () => toast.success(`Activation updated for ${scope} scope.`),
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <SectionCard
      icon={Power}
      title="Activation"
      description="Whether agents may use this connector, and which tools ask before running."
      actions={<ScopeSelect value={scope} onChange={setScope} />}
    >
      <div className="space-y-3">
        <label className="flex items-center gap-2 text-sm">
          <Switch checked={active} onCheckedChange={setActive} /> Active
        </label>
        {(tools.data ?? []).length > 0 && (
          <div>
            <p className="mb-1 text-xs text-muted-foreground">Ask for confirmation before:</p>
            <div className="flex flex-wrap gap-x-4 gap-y-1">
              {(tools.data ?? []).map((t) => (
                <label key={t.name} className="flex items-center gap-1.5 font-mono text-xs">
                  <Checkbox
                    checked={confirmTools.includes(t.name)}
                    onCheckedChange={(c) =>
                      setConfirmTools((xs) =>
                        c === true ? [...xs, t.name] : xs.filter((x) => x !== t.name),
                      )
                    }
                  />
                  {t.name}
                </label>
              ))}
            </div>
          </div>
        )}
        <Button size="sm" disabled={save.isPending} onClick={() => save.mutate()}>
          {save.isPending && <Loader2 className="animate-spin" />} Save activation
        </Button>
      </div>
    </SectionCard>
  );
}

function ConnectorsIdPage() {
  const { id } = Route.useParams();
  const allowed = useAllowed();
  const q = useQuery({ queryKey: QK.connector(id), queryFn: () => connectorsApi.get(id) });
  const [credentialsName, setCredentialsName] = useState("");
  usePageCrumbs(q.data ? [{ label: q.data.name }] : null);
  const canWrite = allowed("POST", `/api/connectors/${id}/credentials`);

  if (q.isLoading) return <Skeleton className="h-96" />;
  if (!q.data) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const c = q.data;
  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <Link
        to="/connectors"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> Connectors
      </Link>
      <PageHeader
        eyebrow={c.is_directory ? "Directory connector" : "Custom connector"}
        title={c.name}
        description={c.description || undefined}
        actions={
          <div className="flex items-center gap-2">
            <Label className="text-xs text-muted-foreground">Use credentials</Label>
            <Input
              className="h-8 w-36"
              placeholder="default"
              value={credentialsName}
              onChange={(e) => setCredentialsName(e.target.value)}
            />
          </div>
        }
      />
      {c.server && <p className="font-mono text-xs text-muted-foreground">{c.server}</p>}
      <ToolsSection connector={c} credentialsName={credentialsName} />
      <AuthenticationSection connector={c} />
      <CredentialsSection connector={c} canWrite={canWrite} />
      {allowed("POST", `/api/connectors/${id}/activation`) && (
        <ActivationSection connector={c} credentialsName={credentialsName} />
      )}
    </div>
  );
}
