/**
 * `/admin/workspaces`: the workspaces, and creating one with a service-account key that is checked
 * with Google Cloud first. The key must work and must not be used by another workspace.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Building2, CheckCircle2, Loader2, Plus, ShieldCheck, XCircle } from "lucide-react";
import { toast } from "sonner";

import { adminApi, type KeyCheckResult } from "@/api/auth";
import { errorMessage } from "@/api/client";
import {
  AdminPage,
  Chip,
  KeyStatusBadge,
  PageHeader,
  Panel,
  WorkerBadge,
} from "@/components/admin/parts";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { PROVIDER } from "@/lib/provider";

export const Route = createFileRoute("/admin/workspaces/")({
  head: () => ({ meta: [{ title: "Workspaces — Admin console" }] }),
  component: WorkspacesPage,
});

const KEY = ["admin", "workspaces"];

function CreateWorkspaceDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [credentials, setCredentials] = useState("");
  const [check, setCheck] = useState<KeyCheckResult | null>(null);

  const reset = () => {
    setName("");
    setDescription("");
    setCredentials("");
    setCheck(null);
  };
  const test = useMutation({
    mutationFn: () => adminApi.checkKey(credentials),
    onSuccess: setCheck,
    onError: (e) => setCheck({ ok: false, status: "error", message: errorMessage(e) }),
  });
  const create = useMutation({
    mutationFn: async () => {
      // The key is checked first, so a bad key never creates a half-made workspace.
      const c = await adminApi.checkKey(credentials);
      setCheck(c);
      if (!c.ok) throw new Error(c.message ?? "Google rejected the key.");
      return adminApi.createWorkspace({
        name: name.trim(),
        description: description.trim(),
        credentials,
      });
    },
    onSuccess: async (w) => {
      toast.success(`Workspace “${w.name}” created`);
      await qc.invalidateQueries({ queryKey: KEY });
      reset();
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>New workspace</DialogTitle>
          <DialogDescription>
            The key is checked with {PROVIDER.cloud} before the workspace is saved. Name the
            workspace after the team, or after the {PROVIDER.account}'s name.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor="ws-name">Name</Label>
            <Input id="ws-name" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          </div>
          <div className="space-y-1">
            <Label htmlFor="ws-desc">Description (optional)</Label>
            <Input
              id="ws-desc"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="ws-key">Service-account key</Label>
            <Textarea
              id="ws-key"
              rows={4}
              className="font-mono text-xs"
              value={credentials}
              onChange={(e) => {
                setCredentials(e.target.value);
                setCheck(null);
              }}
              placeholder="Paste the JSON key file, or a service-account email to impersonate"
              spellCheck={false}
              autoComplete="off"
            />
            <p className="text-xs text-muted-foreground">
              Create it in the project this team should use (IAM → Service accounts → Keys → Add key
              → JSON).
            </p>
          </div>
          {check && (
            <div
              className={`flex items-start gap-2 rounded-md border p-2.5 text-xs ${check.ok ? "border-emerald-500/30 text-emerald-300" : "border-red-500/30 text-red-300"}`}
            >
              {check.ok ? (
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              ) : (
                <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              )}
              <span>
                {check.ok
                  ? "Google accepted the key."
                  : (check.message ?? "Google rejected the key.")}
                {check.hint ? (
                  <span className="block font-mono text-muted-foreground">{check.hint}</span>
                ) : null}
                {check.ok && check.models?.length ? (
                  <span className="block text-muted-foreground">
                    {check.models.length} models available.
                  </span>
                ) : null}
              </span>
            </div>
          )}
        </div>
        <DialogFooter>
          <Button
            variant="outline"
            disabled={!credentials.trim() || test.isPending}
            onClick={() => test.mutate()}
          >
            {test.isPending ? <Loader2 className="animate-spin" /> : <ShieldCheck />} Test key
          </Button>
          <Button
            disabled={!name.trim() || !credentials.trim() || create.isPending}
            onClick={() => create.mutate()}
          >
            {create.isPending ? <Loader2 className="animate-spin" /> : <Plus />} Create
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function WorkspacesPage() {
  const q = useQuery({ queryKey: KEY, queryFn: adminApi.workspaces });
  const [createOpen, setCreateOpen] = useState(false);
  const list = q.data ?? [];
  return (
    <AdminPage>
      <PageHeader
        title="Workspaces"
        description={`A workspace is a team on its own ${PROVIDER.cloud} credentials. Everything its members create — agents, libraries, conversations, workflows — lives in that project and is invisible to other workspaces.`}
        actions={
          <Button onClick={() => setCreateOpen(true)}>
            <Plus /> New workspace
          </Button>
        }
      />
      {q.isLoading ? (
        <Skeleton className="h-64" />
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : list.length === 0 ? (
        <EmptyState
          icon={<Building2 />}
          title="No workspaces"
          description="Create the first one with a service-account key."
        />
      ) : (
        <Panel>
          <ul className="divide-y divide-border">
            {list.map((w) => (
              <li key={w.id}>
                <Link
                  to="/admin/workspaces/$id"
                  params={{ id: w.id }}
                  className="flex flex-wrap items-center gap-3 py-2.5 hover:text-primary"
                >
                  <Building2 className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">
                      {w.name}
                      {w.is_default && <Chip className="ml-2">default</Chip>}
                      {w.disabled && <Chip className="ml-2">disabled</Chip>}
                    </p>
                    <p className="truncate text-xs text-muted-foreground">
                      {w.key_source === "platform"
                        ? "Platform credentials"
                        : (w.key_hint ?? "Stored key")}{" "}
                      · {w.members} member
                      {w.members === 1 ? "" : "s"}
                    </p>
                  </div>
                  {w.worker && (
                    <WorkerBadge state={w.worker.enabled ? w.worker.state : "disabled"} />
                  )}
                  <KeyStatusBadge status={w.key_status} title={w.key_error ?? undefined} />
                </Link>
              </li>
            ))}
          </ul>
        </Panel>
      )}
      <CreateWorkspaceDialog open={createOpen} onOpenChange={setCreateOpen} />
    </AdminPage>
  );
}
