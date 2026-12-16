/**
 * The detail view shared by agent tools (`/tools/$id`) and activities (`/workflows/activities/$id`):
 * code, schema and worked examples, verification report, output contract, version history, test,
 * rebuild from an error, approve or reject, edit, publish to MCP, send to a remote server, delete.
 *
 * Rebuild from an error opens from a failed test, the header, a failed workflow step handed over by
 * `lib/rebuildHandoff`, or on a specific rebuild run (from its notice or a toast).
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import {
  ArrowLeft,
  Check,
  Code2,
  FlaskConical,
  Hammer,
  Loader2,
  Pencil,
  Radio,
  Send,
  Trash2,
  X,
} from "lucide-react";
import { toast } from "sonner";

import { mcpApi, toolsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { remoteServersApi } from "@/api/remoteServers";
import { CodeBlock } from "@/components/shared/CodeBlock";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { PageHeader } from "@/components/shared/PageHeader";
import { SectionCard } from "@/components/shared/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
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
import { StatusPill } from "@/components/ui/StatusPill";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { useAllowed } from "@/lib/policy";
import { takeRebuildHandoff } from "@/lib/rebuildHandoff";
import { isRebuildOf, useRunningRebuild, useRunOpenRequest } from "@/lib/runs/synthesis";
import { isDeletableTool, isEditableTool, TOOL_SOURCE_IDENTITY, toolSource } from "@/lib/status";
import type { TrackedRun } from "@/stores/runs";
import type { Tool } from "@/types";

import { RebuildFromErrorDialog } from "./RebuildFromErrorDialog";
import { schemaEntries, toolDescription, toolStatusIdentity } from "./ToolCard";
import { ToolTestDialog, type RebuildPrefill } from "./ToolTestDialog";
import {
  OutputContractPanel,
  VerificationReportPanel,
  VersionHistoryPanel,
} from "./VerificationPanels";

export type ToolDetailVariant = "tool" | "activity";

const VARIANT = {
  tool: { noun: "Tool", list: "/tools", listLabel: "Tools", eyebrow: "Agent tool" },
  activity: {
    noun: "Activity",
    list: "/workflows/activities",
    listLabel: "Activities",
    eyebrow: "Workflow activity",
  },
} as const;

function ParamTable({ tool }: { tool: Tool }) {
  const entries = schemaEntries(tool);
  const schema = (tool.spec?.input_schema ?? {}) as { required?: unknown };
  const required = new Set(Array.isArray(schema.required) ? schema.required.map(String) : []);
  if (!entries.length) return <p className="text-sm text-muted-foreground">No parameters.</p>;
  return (
    <div className="custom-scrollbar overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left text-[11px] text-muted-foreground uppercase">
            <th className="py-1.5 pr-3 font-medium">Name</th>
            <th className="py-1.5 pr-3 font-medium">Type</th>
            <th className="py-1.5 font-medium">Description</th>
          </tr>
        </thead>
        <tbody>
          {entries.map(([name, p]) => (
            <tr key={name} className="border-b border-border/50 align-top">
              <td className="py-1.5 pr-3 font-mono text-xs">
                {name}
                {required.has(name) && <span className="text-red-400">*</span>}
              </td>
              <td className="py-1.5 pr-3 font-mono text-xs text-muted-foreground">
                {Array.isArray(p["enum"])
                  ? (p["enum"] as unknown[]).map(String).join(" | ")
                  : String(p["type"] ?? "any")}
              </td>
              <td className="py-1.5 text-xs text-muted-foreground">
                {String(p["description"] ?? "")}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ExamplesCard({ tool }: { tool: Tool }) {
  const examples = tool.spec?.examples ?? [];
  if (!examples.length) return null;
  return (
    <SectionCard title="Worked examples" description="Every version must reproduce these.">
      <div className="space-y-3">
        {examples.map((ex, i) => (
          <div key={i} className="space-y-1">
            <p className="text-xs font-medium">
              Example {i + 1}
              {ex.note ? (
                <span className="font-normal text-muted-foreground">: {ex.note}</span>
              ) : null}
            </p>
            <div className="grid gap-2 md:grid-cols-2">
              <CodeBlock code={JSON.stringify(ex.input, null, 2)} maxHeight={200} />
              <CodeBlock code={JSON.stringify(ex.output ?? null, null, 2)} maxHeight={200} />
            </div>
          </div>
        ))}
      </div>
    </SectionCard>
  );
}

function RejectDialog({
  open,
  onOpenChange,
  onReject,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onReject: (reason: string) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open) setReason("");
  }, [open]);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Reject this version</DialogTitle>
          <DialogDescription>It is kept for reference but never runs.</DialogDescription>
        </DialogHeader>
        <Textarea
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="Reason (optional)"
        />
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              void onReject(reason.trim()).finally(() => setBusy(false));
            }}
          >
            {busy ? <Loader2 className="animate-spin" /> : <X />} Reject
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function PickTargetDialog({
  open,
  onOpenChange,
  title,
  description,
  options,
  loading,
  empty,
  action,
  onPick,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  title: string;
  description: string;
  options: { value: string; label: string }[];
  loading: boolean;
  empty: string;
  action: string;
  onPick: (value: string) => Promise<void>;
}) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open) setValue(options[0]?.value ?? "");
  }, [open, options]);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {loading ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading…
          </p>
        ) : options.length === 0 ? (
          <p className="text-sm text-muted-foreground">{empty}</p>
        ) : (
          <Select value={value} onValueChange={setValue}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {options.map((o) => (
                <SelectItem key={o.value} value={o.value}>
                  {o.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            disabled={busy || !value}
            onClick={() => {
              setBusy(true);
              void onPick(value).finally(() => setBusy(false));
            }}
          >
            {busy ? <Loader2 className="animate-spin" /> : <Send />} {action}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function EditCard({ tool, onDone }: { tool: Tool; onDone: () => void }) {
  const qc = useQueryClient();
  const [code, setCode] = useState(tool.source_code ?? "");
  const [description, setDescription] = useState(toolDescription(tool));
  const [busy, setBusy] = useState(false);

  const save = async () => {
    const body: { source_code?: string; description?: string } = {};
    if (code !== (tool.source_code ?? "")) body.source_code = code;
    if (description !== toolDescription(tool)) body.description = description;
    if (!Object.keys(body).length) return onDone();
    setBusy(true);
    try {
      const r = await toolsApi.update(tool.id, body);
      toast.success(r.message ?? "Saved. The edit was verified against the worked examples.");
      await qc.invalidateQueries({ queryKey: QK.tools() });
      onDone();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <SectionCard
      icon={Pencil}
      title="Edit"
      description="A code edit makes a new version, verified against the worked examples before it is kept."
      actions={
        <div className="flex gap-1.5">
          <Button size="sm" variant="outline" onClick={onDone}>
            Cancel
          </Button>
          <Button size="sm" disabled={busy} onClick={() => void save()}>
            {busy ? <Loader2 className="animate-spin" /> : <Check />} Save
          </Button>
        </div>
      }
    >
      <div className="space-y-3">
        <div className="space-y-1">
          <Label className="text-xs">Description</Label>
          <Input value={description} onChange={(e) => setDescription(e.target.value)} />
        </div>
        <div className="space-y-1">
          <Label className="text-xs">Source code</Label>
          <Textarea
            value={code}
            onChange={(e) => setCode(e.target.value)}
            spellCheck={false}
            className="min-h-[420px] font-mono text-xs"
          />
        </div>
      </div>
    </SectionCard>
  );
}

export function ToolDetail({ id, variant }: { id: string; variant: ToolDetailVariant }) {
  const v = VARIANT[variant];
  const qc = useQueryClient();
  const navigate = useNavigate();
  const allowed = useAllowed();
  const query = useQuery({ queryKey: QK.tool(id), queryFn: () => toolsApi.get(id) });
  const tool = query.data ?? null;

  const [testOpen, setTestOpen] = useState(false);
  const [rebuildOpen, setRebuildOpen] = useState(false);
  const [rebuildPrefill, setRebuildPrefill] = useState<RebuildPrefill | null>(null);
  const [rebuildRunId, setRebuildRunId] = useState<string | null>(null);
  const [rejectOpen, setRejectOpen] = useState(false);
  const [mcpOpen, setMcpOpen] = useState(false);
  const [remoteOpen, setRemoteOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState<null | "approve" | "delete">(null);

  const running = useRunningRebuild(tool);
  const mcpServers = useQuery({
    queryKey: QK.mcpServers(),
    queryFn: mcpApi.servers,
    enabled: mcpOpen,
  });
  const remoteServers = useQuery({
    queryKey: [...QK.remoteServers(), "tool"],
    queryFn: () => remoteServersApi.list("tool"),
    enabled: remoteOpen,
  });

  const openRebuild = useCallback((prefill: RebuildPrefill | null, runId: string | null = null) => {
    setRebuildPrefill(prefill);
    setRebuildRunId(runId);
    setTestOpen(false);
    setRebuildOpen(true);
  }, []);

  // A failed workflow step handed over from a run page.
  useEffect(() => {
    if (!tool) return;
    const handed = takeRebuildHandoff(tool.name);
    if (handed) openRebuild(handed);
  }, [tool, openRebuild]);

  // "Open" on a rebuild run's notice or toast.
  const accepts = useCallback((run: TrackedRun) => !!tool && isRebuildOf(run, tool), [tool]);
  const openRun = useCallback((run: TrackedRun) => openRebuild(null, run.id), [openRebuild]);
  useRunOpenRequest(accepts, openRun);

  const mcpOptions = useMemo(
    () => (mcpServers.data ?? []).map((s) => ({ value: s.name, label: s.name })),
    [mcpServers.data],
  );
  const remoteOptions = useMemo(
    () =>
      (remoteServers.data ?? []).map((s) => ({
        value: String(s.id),
        label: `${s.name} (${s.provider_label})`,
      })),
    [remoteServers.data],
  );

  if (query.isLoading)
    return (
      <div className="space-y-4">
        <Skeleton className="h-10 w-1/3" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  if (!tool)
    return (
      <ErrorState
        error={query.error ?? new Error(`${v.noun} not found.`)}
        onRetry={() => void query.refetch()}
      />
    );

  const source = tool.source ?? toolSource(tool.id);
  const dynamic = source === "dynamic";
  const status = String(tool.status ?? "").toLowerCase();
  const approved = status === "approved" || status === "active";
  const pending = status === "pending_approval" || status === "pending";
  const base = `/api/tools/${tool.id}`;
  const canApprove = dynamic && pending && allowed("POST", `${base}/approve`);
  const canEdit = isEditableTool(tool.id) && allowed("PUT", base);
  const canDelete = isDeletableTool(tool.id, tool.name) && allowed("DELETE", base);
  const canTest = dynamic && approved && allowed("POST", `${base}/test`);
  const canRebuild = dynamic && allowed("POST", "/api/runs/rebuild");
  const canPublish = dynamic && approved && allowed("POST", `${base}/publish-mcp`);
  const canSend =
    dynamic && approved && variant === "tool" && allowed("POST", "/api/remote-servers/0/send-tool");

  const refresh = () => qc.invalidateQueries({ queryKey: QK.tools() });

  const approve = async () => {
    setBusy("approve");
    try {
      await toolsApi.approve(tool.id);
      toast.success(`${v.noun} approved.`);
      await refresh();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  const reject = async (reason: string) => {
    try {
      await toolsApi.reject(tool.id, reason || undefined);
      toast.success(`${v.noun} rejected.`);
      setRejectOpen(false);
      await refresh();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  const remove = async () => {
    if (!window.confirm(`Delete ${v.noun.toLowerCase()} '${tool.name}' v${tool.version ?? ""}?`))
      return;
    setBusy("delete");
    try {
      const r = await toolsApi.remove(tool.id);
      const detached = Array.isArray(r["detached_from"]) ? (r["detached_from"] as string[]) : [];
      toast.success(`${v.noun} deleted.`, {
        description: detached.length ? `Removed from agents: ${detached.join(", ")}` : undefined,
      });
      await refresh();
      void navigate({ to: v.list as never });
    } catch (e) {
      const detail = (
        e as { response?: { status?: number; data?: { detail?: { users?: unknown } } } }
      ).response;
      const users =
        detail?.status === 409 && Array.isArray(detail.data?.detail?.users)
          ? (detail.data.detail.users as unknown[])
          : [];
      toast.error(errorMessage(e), {
        description: users.length
          ? `In use by: ${users.map((u) => (typeof u === "string" ? u : JSON.stringify(u))).join(", ")}`
          : undefined,
      });
    } finally {
      setBusy(null);
    }
  };

  const publish = async (server: string) => {
    try {
      const r = await toolsApi.publishMcp(tool.id, server);
      if (r.status === "error") throw new Error(r.message ?? "Publishing failed.");
      toast.success(`Published to MCP server ${server}.`);
      setMcpOpen(false);
      await refresh();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  const send = async (serverId: string) => {
    try {
      const r = await remoteServersApi.sendTool(serverId, tool.id);
      if (r.status !== "sent") throw new Error(r.message ?? r.error ?? "Sending failed.");
      toast.success("Sent to remote server.");
      setRemoteOpen(false);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  return (
    <div className="space-y-5">
      <Link
        to={v.list as never}
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-3.5 w-3.5" /> {v.listLabel}
      </Link>
      <PageHeader
        eyebrow={v.eyebrow}
        title={
          <span className="flex flex-wrap items-center gap-2">
            <span className="font-mono">{tool.name}</span>
            {tool.version && (
              <span className="text-base font-normal text-muted-foreground">v{tool.version}</span>
            )}
            {dynamic ? (
              <StatusPill identity={toolStatusIdentity(tool.status)} />
            ) : (
              <StatusPill identity={TOOL_SOURCE_IDENTITY[source]} />
            )}
            {tool.is_active && dynamic && <Badge variant="outline">active</Badge>}
          </span>
        }
        description={toolDescription(tool) || undefined}
        actions={
          <div className="flex flex-wrap gap-1.5">
            {canApprove && (
              <>
                <Button size="sm" disabled={!!busy} onClick={() => void approve()}>
                  {busy === "approve" ? <Loader2 className="animate-spin" /> : <Check />} Approve
                </Button>
                <Button size="sm" variant="outline" onClick={() => setRejectOpen(true)}>
                  <X /> Reject
                </Button>
              </>
            )}
            {canTest && (
              <Button size="sm" variant="outline" onClick={() => setTestOpen(true)}>
                <FlaskConical /> Test
              </Button>
            )}
            {canRebuild && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => openRebuild(null, running?.id ?? null)}
              >
                {running ? <Loader2 className="animate-spin" /> : <Hammer />}{" "}
                {running ? "Rebuilding…" : "Rebuild from an error"}
              </Button>
            )}
            {canEdit && !editing && (
              <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
                <Pencil /> Edit
              </Button>
            )}
            {canPublish && (
              <Button size="sm" variant="outline" onClick={() => setMcpOpen(true)}>
                <Radio /> Publish to MCP
              </Button>
            )}
            {canSend && (
              <Button size="sm" variant="outline" onClick={() => setRemoteOpen(true)}>
                <Send /> Send to server
              </Button>
            )}
            {canDelete && (
              <Button
                size="sm"
                variant="outline"
                className="text-red-400"
                disabled={!!busy}
                onClick={() => void remove()}
              >
                {busy === "delete" ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
              </Button>
            )}
          </div>
        }
      />

      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {tool.kind && <Badge variant="outline">{tool.kind}</Badge>}
        {tool.side_effects && (
          <Badge
            variant="outline"
            className={tool.side_effects !== "none" ? "border-amber-500/30 text-amber-400" : ""}
          >
            side effects: {tool.side_effects}
          </Badge>
        )}
        {tool.review_required && <Badge variant="outline">review required</Badge>}
        {tool.mcp_published && (
          <Badge variant="outline">MCP: {tool.mcp_server_name ?? "published"}</Badge>
        )}
        {!!tool.secrets?.length && <span>Secrets: {tool.secrets.join(", ")}</span>}
        {tool.hash && <span className="font-mono">#{tool.hash.slice(0, 12)}</span>}
        <CreatedAt value={tool.created_at} prefix="Created" />
      </div>

      {editing ? (
        <EditCard tool={tool} onDone={() => setEditing(false)} />
      ) : (
        <Tabs defaultValue="code">
          <TabsList>
            <TabsTrigger value="code">Code</TabsTrigger>
            <TabsTrigger value="schema">Schema</TabsTrigger>
            {dynamic && <TabsTrigger value="verification">Verification</TabsTrigger>}
            {dynamic && <TabsTrigger value="versions">Versions</TabsTrigger>}
          </TabsList>
          <TabsContent value="code" className="mt-4 space-y-4">
            <SectionCard icon={Code2} title="Source code">
              {tool.source_code ? (
                <CodeBlock code={tool.source_code} language="python" maxHeight={600} />
              ) : (
                <p className="text-sm text-muted-foreground">
                  Built into the platform; there is no code to show.
                </p>
              )}
            </SectionCard>
            {tool.sandbox_output && (
              <SectionCard title="Sandbox output">
                <CodeBlock code={tool.sandbox_output} maxHeight={300} />
              </SectionCard>
            )}
          </TabsContent>
          <TabsContent value="schema" className="mt-4 space-y-4">
            <SectionCard title="Parameters">
              <ParamTable tool={tool} />
            </SectionCard>
            <ExamplesCard tool={tool} />
            <SectionCard title="Raw schema">
              <CodeBlock
                code={JSON.stringify(tool.schema ?? {}, null, 2)}
                language="json"
                maxHeight={400}
              />
            </SectionCard>
          </TabsContent>
          {dynamic && (
            <TabsContent value="verification" className="mt-4 space-y-4">
              <VerificationReportPanel report={tool.report} />
              <OutputContractPanel tool={tool} />
            </TabsContent>
          )}
          {dynamic && (
            <TabsContent value="versions" className="mt-4">
              <VersionHistoryPanel tool={tool} basePath={v.list} />
            </TabsContent>
          )}
        </Tabs>
      )}

      <ToolTestDialog
        tool={tool}
        open={testOpen}
        onOpenChange={setTestOpen}
        onRebuild={canRebuild ? (p) => openRebuild(p) : undefined}
      />
      <RebuildFromErrorDialog
        tool={tool}
        open={rebuildOpen}
        onOpenChange={setRebuildOpen}
        prefill={rebuildPrefill}
        runId={rebuildRunId}
      />
      <RejectDialog open={rejectOpen} onOpenChange={setRejectOpen} onReject={reject} />
      <PickTargetDialog
        open={mcpOpen}
        onOpenChange={setMcpOpen}
        title="Publish to an MCP server"
        description="The server then offers this version as an MCP tool."
        options={mcpOptions}
        loading={mcpServers.isLoading}
        empty="No MCP servers are registered."
        action="Publish"
        onPick={publish}
      />
      <PickTargetDialog
        open={remoteOpen}
        onOpenChange={setRemoteOpen}
        title="Send to a remote server"
        description="Installs this version on a server that receives tools."
        options={remoteOptions}
        loading={remoteServers.isLoading}
        empty="No remote servers receive tools. Add one under Remote servers."
        action="Send"
        onPick={send}
      />
    </div>
  );
}
