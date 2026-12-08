/**
 * `/admin/workspaces/$id`: one workspace — details, its service-account key (re-check and rotate),
 * its workflow worker, members, and deletion. The key is never displayed; only its status is.
 * The server refuses deleting a workspace with members or data, and protects the Default workspace.
 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ChevronLeft, KeyRound, Loader2, Power, RefreshCw, Save, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { adminApi, type AdminWorkspace } from "@/api/auth";
import { errorMessage } from "@/api/client";
import {
  AdminPage,
  Chip,
  Confirm,
  KeyStatusBadge,
  PageHeader,
  Panel,
  UserStatusBadge,
  WorkerBadge,
} from "@/components/admin/parts";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { PROVIDER } from "@/lib/provider";
import { formatRelative, formatTimestamp } from "@/lib/status";

export const Route = createFileRoute("/admin/workspaces/$id")({
  head: () => ({ meta: [{ title: "Workspace — Admin console" }] }),
  component: WorkspaceDetailPage,
});

/** The server's error code (`{detail, code}`), e.g. `other_workspace`. */
export function errorCode(e: unknown): string | undefined {
  return (e as { response?: { data?: { code?: string } } } | null)?.response?.data?.code;
}

function useRefresh(id: string) {
  const qc = useQueryClient();
  return () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: ["admin", "workspace", id] }),
      qc.invalidateQueries({ queryKey: ["admin", "workspaces"] }),
    ]);
}

function DetailsPanel({ ws }: { ws: AdminWorkspace }) {
  const refresh = useRefresh(ws.id);
  const [name, setName] = useState(ws.name);
  const [description, setDescription] = useState(ws.description);
  useEffect(() => {
    setName(ws.name);
    setDescription(ws.description);
  }, [ws]);
  const save = useMutation({
    mutationFn: () =>
      adminApi.updateWorkspace(ws.id, { name: name.trim(), description: description.trim() }),
    onSuccess: async () => {
      toast.success("Saved");
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const dirty = name.trim() !== ws.name || description.trim() !== ws.description;
  return (
    <Panel
      title="Details"
      actions={
        <Button
          size="sm"
          disabled={!dirty || !name.trim() || save.isPending}
          onClick={() => save.mutate()}
        >
          <Save /> Save
        </Button>
      }
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor="ws-name">Name</Label>
          <Input id="ws-name" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="ws-desc">Description</Label>
          <Input
            id="ws-desc"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>
      </div>
      {ws.data && Object.keys(ws.data).length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1">
          {Object.entries(ws.data).map(([table, n]) => (
            <Chip key={table}>
              {n} {table.replace(/_/g, " ")}
            </Chip>
          ))}
        </div>
      )}
    </Panel>
  );
}

function KeyPanel({ ws }: { ws: AdminWorkspace }) {
  const refresh = useRefresh(ws.id);
  const [credentials, setCredentials] = useState("");
  const [otherProject, setOtherProject] = useState(false);
  const platform = ws.key_source === "platform" || ws.is_default;

  const recheck = useMutation({
    mutationFn: () => adminApi.recheckKey(ws.id),
    onSuccess: async (w) => {
      if (w.key_status === "valid") toast.success("Google accepted the credentials");
      else toast.error(`Google rejected the credentials${w.key_error ? `: ${w.key_error}` : ""}`);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const rotate = useMutation({
    mutationFn: (allowOther: boolean) => adminApi.rotateKey(ws.id, credentials, allowOther),
    onSuccess: async (r) => {
      toast.success(
        r.same_project === true
          ? `Key replaced — same ${PROVIDER.account} confirmed`
          : r.same_project === false
            ? `Key replaced — the workspace now uses a different ${PROVIDER.account}`
            : "Key replaced",
      );
      setCredentials("");
      setOtherProject(false);
      await refresh();
    },
    onError: (e) => {
      if (errorCode(e) === "other_workspace") setOtherProject(true);
      else toast.error(errorMessage(e));
    },
  });

  return (
    <Panel
      title="Service-account key"
      description={`Every ${PROVIDER.cloud} call this workspace makes — models, libraries, traces — uses these credentials.`}
      actions={
        <Button
          size="sm"
          variant="outline"
          disabled={recheck.isPending}
          onClick={() => recheck.mutate()}
        >
          {recheck.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Check again
        </Button>
      }
    >
      <dl className="grid grid-cols-[9rem_1fr] gap-y-1.5 text-sm">
        <dt className="text-muted-foreground">Status</dt>
        <dd>
          <KeyStatusBadge status={ws.key_status} />
          {ws.key_error && <p className="mt-1 text-xs text-red-400">{ws.key_error}</p>}
        </dd>
        <dt className="text-muted-foreground">Source</dt>
        <dd>
          {platform
            ? `The platform's ${PROVIDER.credentialPlural} (the VM's service account)`
            : `A stored key, version ${ws.key_version}`}
        </dd>
        {ws.key_hint && (
          <>
            <dt className="text-muted-foreground">Identity</dt>
            <dd className="font-mono text-xs">{ws.key_hint}</dd>
          </>
        )}
        {ws.key_fingerprint && (
          <>
            <dt className="text-muted-foreground">Fingerprint</dt>
            <dd className="font-mono text-xs">{ws.key_fingerprint}</dd>
          </>
        )}
        <dt className="text-muted-foreground">Last checked</dt>
        <dd>{ws.key_checked_at ? formatRelative(ws.key_checked_at) : "Never"}</dd>
        {ws.key_rotated_at && (
          <>
            <dt className="text-muted-foreground">Replaced</dt>
            <dd>{formatTimestamp(ws.key_rotated_at)}</dd>
          </>
        )}
      </dl>
      {platform ? (
        <p className="mt-4 text-xs text-muted-foreground">
          The Default workspace uses the platform's {PROVIDER.credentialPlural}; change them on the
          Settings page.
        </p>
      ) : (
        <div className="mt-4 space-y-2 border-t border-border pt-4">
          <Label htmlFor="ws-rotate">Replace the key</Label>
          <Textarea
            id="ws-rotate"
            rows={4}
            className="font-mono text-xs"
            value={credentials}
            onChange={(e) => setCredentials(e.target.value)}
            placeholder="Paste the JSON key file, or a service-account email to impersonate"
            spellCheck={false}
            autoComplete="off"
          />
          <p className="text-xs text-muted-foreground">
            Use a key from the same {PROVIDER.account}, so the workspace's agents, libraries and
            conversations stay reachable.
          </p>
          <Button
            size="sm"
            disabled={!credentials.trim() || rotate.isPending}
            onClick={() => rotate.mutate(false)}
          >
            {rotate.isPending ? <Loader2 className="animate-spin" /> : <KeyRound />} Replace key
          </Button>
        </div>
      )}
      <Confirm
        open={otherProject}
        onOpenChange={setOtherProject}
        title={`This key is for a different ${PROVIDER.account}`}
        description="The workspace's agents, libraries and conversations were created in its current project and would become unreachable with this key. Use it anyway?"
        confirmLabel="Use this key"
        destructive
        pending={rotate.isPending}
        onConfirm={() => rotate.mutate(true)}
      />
    </Panel>
  );
}

function WorkerPanel({ ws }: { ws: AdminWorkspace }) {
  const w = ws.worker;
  return (
    <Panel
      title="Workflow worker"
      description={`Runs this workspace's published workflows on ${PROVIDER.workflows}, on its own credentials.`}
      actions={w && <WorkerBadge state={w.enabled ? w.state : "disabled"} />}
    >
      {!w ? (
        <p className="text-sm text-muted-foreground">No worker information.</p>
      ) : !w.enabled ? (
        <p className="text-sm text-muted-foreground">
          Workflow workers are turned off on this platform (WORKFLOW_WORKER_ENABLED=false).
        </p>
      ) : (
        <div className="space-y-2 text-sm">
          {w.stale && (
            <p className="text-xs text-amber-400">
              The worker status is out of date: the supervisor has not reported recently.
            </p>
          )}
          <dl className="grid grid-cols-[9rem_1fr] gap-y-1">
            <dt className="text-muted-foreground">Restarts</dt>
            <dd>{w.restarts ?? 0}</dd>
            {w.started_at && (
              <>
                <dt className="text-muted-foreground">Started</dt>
                <dd>{formatRelative(w.started_at)}</dd>
              </>
            )}
            {w.last_error && (
              <>
                <dt className="text-muted-foreground">Last error</dt>
                <dd className="text-xs break-words text-red-400">{w.last_error}</dd>
              </>
            )}
          </dl>
          <div>
            <p className="mb-1 text-xs text-muted-foreground">
              Published workflows ({w.published_workflows.length})
            </p>
            {w.published_workflows.length === 0 ? (
              <p className="text-xs text-muted-foreground">None yet.</p>
            ) : (
              <div className="flex flex-wrap gap-1">
                {w.published_workflows.map((name) => (
                  <Chip key={name} className="font-mono">
                    {name}
                  </Chip>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </Panel>
  );
}

function MembersPanel({ ws }: { ws: AdminWorkspace }) {
  const members = useQuery({
    queryKey: ["admin", "workspace", ws.id, "members"],
    queryFn: () => adminApi.members(ws.id),
  });
  return (
    <Panel
      title={`Members (${ws.members})`}
      description="Change someone's access from their user page."
    >
      {members.isLoading ? (
        <Skeleton className="h-24" />
      ) : (members.data ?? []).length === 0 ? (
        <p className="text-sm text-muted-foreground">No members yet.</p>
      ) : (
        <ul className="divide-y divide-border">
          {(members.data ?? []).map((m) => (
            <li key={m.user_id}>
              <Link
                to="/admin/users/$id"
                params={{ id: m.user_id }}
                className="flex items-center gap-3 py-2 text-sm hover:text-primary"
              >
                <span className="min-w-0 flex-1 truncate">
                  {m.name || m.email}{" "}
                  <span className="text-xs text-muted-foreground">{m.email}</span>
                </span>
                <Chip>{m.role_name ?? "no role"}</Chip>
                <UserStatusBadge status={m.status} />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

function DangerPanel({ ws }: { ws: AdminWorkspace }) {
  const refresh = useRefresh(ws.id);
  const navigate = useNavigate();
  const [confirm, setConfirm] = useState<null | "disable" | "delete">(null);
  const toggle = useMutation({
    mutationFn: () => adminApi.updateWorkspace(ws.id, { disabled: !ws.disabled }),
    onSuccess: async () => {
      toast.success(ws.disabled ? "Workspace enabled" : "Workspace disabled");
      setConfirm(null);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const del = useMutation({
    mutationFn: () => adminApi.deleteWorkspace(ws.id),
    onSuccess: async () => {
      toast.success("Workspace deleted");
      await refresh();
      void navigate({ to: "/admin/workspaces" });
    },
    onError: (e) => {
      setConfirm(null);
      toast.error(errorMessage(e));
    },
  });
  if (ws.is_default)
    return (
      <Panel title="Danger zone">
        <p className="text-sm text-muted-foreground">
          The Default workspace cannot be disabled or deleted.
        </p>
      </Panel>
    );
  return (
    <Panel title="Danger zone" className="border-red-500/30">
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={() => (ws.disabled ? toggle.mutate() : setConfirm("disable"))}
        >
          <Power /> {ws.disabled ? "Enable" : "Disable"}
        </Button>
        <Button
          size="sm"
          variant="outline"
          className="text-red-400"
          onClick={() => setConfirm("delete")}
        >
          <Trash2 /> Delete
        </Button>
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        A workspace can be deleted only once it has no members and owns no data; disable it instead
        to keep its work.
      </p>
      <Confirm
        open={confirm === "disable"}
        onOpenChange={(o) => !o && setConfirm(null)}
        title={`Disable ${ws.name}?`}
        description="Its members cannot open it until it is enabled again. Nothing is deleted."
        confirmLabel="Disable"
        destructive
        pending={toggle.isPending}
        onConfirm={() => toggle.mutate()}
      />
      <Confirm
        open={confirm === "delete"}
        onOpenChange={(o) => !o && setConfirm(null)}
        title={`Delete ${ws.name}?`}
        description="The workspace and its stored key are removed. This cannot be undone."
        confirmLabel="Delete"
        destructive
        pending={del.isPending}
        onConfirm={() => del.mutate()}
      />
    </Panel>
  );
}

function WorkspaceDetailPage() {
  const { id } = Route.useParams();
  const q = useQuery({
    queryKey: ["admin", "workspace", id],
    queryFn: () => adminApi.workspace(id),
  });
  usePageCrumbs(
    q.data ? [{ label: "Workspaces", to: "/admin/workspaces" }, { label: q.data.name }] : null,
  );

  if (q.isLoading)
    return (
      <AdminPage>
        <Skeleton className="h-96" />
      </AdminPage>
    );
  if (!q.data)
    return (
      <AdminPage>
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      </AdminPage>
    );
  const ws = q.data;
  return (
    <AdminPage className="max-w-4xl">
      <Link
        to="/admin/workspaces"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> Workspaces
      </Link>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-2">
            {ws.name}
            {ws.is_default && <Chip>default</Chip>}
            {ws.disabled && <Chip>disabled</Chip>}
          </span>
        }
        description={ws.description || undefined}
      />
      <DetailsPanel ws={ws} />
      <KeyPanel ws={ws} />
      <WorkerPanel ws={ws} />
      <MembersPanel ws={ws} />
      <DangerPanel ws={ws} />
    </AdminPage>
  );
}
