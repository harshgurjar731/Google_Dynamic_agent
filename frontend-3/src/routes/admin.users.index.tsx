/** `/admin/users`: the users, filterable, and inviting new ones into at least one workspace. */
import { useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { UserPlus, Users } from "lucide-react";
import { toast } from "sonner";

import { adminApi, type AdminLink } from "@/api/auth";
import { errorMessage } from "@/api/client";
import {
  AdminPage,
  Chip,
  LinkDialog,
  MembershipEditor,
  PageHeader,
  Panel,
  UserStatusBadge,
  useWorkspacesAndRoles,
  type MembershipRow,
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { formatRelative } from "@/lib/status";

export const Route = createFileRoute("/admin/users/")({
  head: () => ({ meta: [{ title: "Users — Admin console" }] }),
  component: UsersPage,
});

const ALL = "__all__";

function InviteUserDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (link: AdminLink | null) => void;
}) {
  const qc = useQueryClient();
  const { workspaces, roles } = useWorkspacesAndRoles();
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [rows, setRows] = useState<MembershipRow[]>([]);

  // Start with the first workspace and the viewer role, so the one required membership is there.
  const firstRow = (): MembershipRow[] => {
    const ws = workspaces.find((w) => !w.disabled) ?? workspaces[0];
    const role = roles.find((r) => r.system_key === "viewer") ?? roles[0];
    return ws && role ? [{ workspace_id: ws.id, role_id: role.id }] : [];
  };

  const create = useMutation({
    mutationFn: () =>
      adminApi.createUser({
        email: email.trim(),
        name: name.trim(),
        memberships: rows.filter((r) => r.workspace_id && r.role_id),
      }),
    onSuccess: async (r) => {
      toast.success(`${r.name || r.email} invited`);
      await qc.invalidateQueries({ queryKey: ["admin", "users"] });
      setEmail("");
      setName("");
      setRows([]);
      onOpenChange(false);
      onCreated(r.link);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const complete = rows.filter((r) => r.workspace_id && r.role_id).length > 0;

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (o && rows.length === 0) setRows(firstRow());
        onOpenChange(o);
      }}
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Invite a user</DialogTitle>
          <DialogDescription>
            They set their own password from the invite link, which you send them yourself.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="user-email">Email</Label>
              <Input
                id="user-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoFocus
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="user-name">Name (optional)</Label>
              <Input id="user-name" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
          </div>
          <div className="space-y-1">
            <Label>Workspaces and roles</Label>
            <MembershipEditor value={rows} onChange={setRows} />
            {!complete && (
              <p className="text-xs text-amber-400">A user needs at least one workspace.</p>
            )}
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            disabled={!email.trim() || !complete || create.isPending}
            onClick={() => create.mutate()}
          >
            <UserPlus /> Invite
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function UsersPage() {
  const { workspaces } = useWorkspacesAndRoles();
  const [query, setQuery] = useState("");
  const [workspace, setWorkspace] = useState(ALL);
  const [status, setStatus] = useState(ALL);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [link, setLink] = useState<AdminLink | null>(null);

  const params = {
    ...(query.trim() ? { q: query.trim() } : {}),
    ...(workspace !== ALL ? { workspace_id: workspace } : {}),
    ...(status !== ALL ? { status } : {}),
  };
  const users = useQuery({
    queryKey: ["admin", "users", params],
    queryFn: () => adminApi.users(params),
    placeholderData: keepPreviousData,
  });

  return (
    <AdminPage>
      <PageHeader
        title="Users"
        description="People who sign in to the control plane, and the workspaces they belong to."
        actions={
          <Button onClick={() => setInviteOpen(true)}>
            <UserPlus /> Invite user
          </Button>
        }
      />
      <div className="flex flex-wrap gap-2">
        <Input
          className="h-9 w-64"
          placeholder="Search name or email"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <Select value={workspace} onValueChange={setWorkspace}>
          <SelectTrigger className="h-9 w-48">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All workspaces</SelectItem>
            {workspaces.map((w) => (
              <SelectItem key={w.id} value={w.id}>
                {w.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select value={status} onValueChange={setStatus}>
          <SelectTrigger className="h-9 w-36">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Any status</SelectItem>
            <SelectItem value="active">Active</SelectItem>
            <SelectItem value="invited">Invited</SelectItem>
            <SelectItem value="disabled">Disabled</SelectItem>
          </SelectContent>
        </Select>
      </div>
      {users.isLoading ? (
        <Skeleton className="h-64" />
      ) : users.error && !users.data ? (
        <ErrorState error={users.error} onRetry={() => void users.refetch()} />
      ) : (users.data ?? []).length === 0 ? (
        <EmptyState
          icon={<Users />}
          title="No users"
          description={
            Object.keys(params).length
              ? "Nobody matches these filters."
              : "Invite the first person into a workspace."
          }
        />
      ) : (
        <Panel>
          <ul className="divide-y divide-border">
            {(users.data ?? []).map((u) => (
              <li key={u.id}>
                <Link
                  to="/admin/users/$id"
                  params={{ id: u.id }}
                  className="flex flex-wrap items-center gap-3 py-2.5 hover:text-primary"
                >
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">{u.name || u.email}</p>
                    <p className="truncate text-xs text-muted-foreground">
                      {u.email} ·{" "}
                      {u.last_login_at
                        ? `last signed in ${formatRelative(u.last_login_at)}`
                        : "never signed in"}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {(u.memberships ?? []).slice(0, 3).map((m) => (
                      <Chip key={m.workspace_id}>
                        {m.workspace_name} · {m.role_name ?? "no role"}
                      </Chip>
                    ))}
                    {(u.memberships?.length ?? 0) > 3 && (
                      <Chip>+{(u.memberships?.length ?? 0) - 3}</Chip>
                    )}
                  </div>
                  <UserStatusBadge
                    status={u.status}
                    locked={u.locked}
                    mustChange={u.must_change_password}
                  />
                </Link>
              </li>
            ))}
          </ul>
        </Panel>
      )}
      <InviteUserDialog open={inviteOpen} onOpenChange={setInviteOpen} onCreated={setLink} />
      <LinkDialog link={link} onClose={() => setLink(null)} />
    </AdminPage>
  );
}
