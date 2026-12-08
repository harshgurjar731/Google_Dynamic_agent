/**
 * `/admin/users/$id`: one user — workspace access and roles, details, sign-in state (unlock, sign-in
 * link, revoke sessions), and disable, enable or delete. Membership changes apply on the user's
 * next request; their sessions are not ended.
 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ChevronLeft, Link2, LogOut, Power, Save, Trash2, Unlock } from "lucide-react";
import { toast } from "sonner";

import { adminApi, type AdminLink, type AdminUser } from "@/api/auth";
import { errorMessage } from "@/api/client";
import {
  AdminPage,
  Confirm,
  describeAction,
  LinkDialog,
  MembershipEditor,
  OutcomeDot,
  PageHeader,
  Panel,
  UserStatusBadge,
  type MembershipRow,
} from "@/components/admin/parts";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { formatRelative, formatTimestamp } from "@/lib/status";

export const Route = createFileRoute("/admin/users/$id")({
  head: () => ({ meta: [{ title: "User — Admin console" }] }),
  component: UserDetailPage,
});

function useRefresh(id: string) {
  const qc = useQueryClient();
  return () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: ["admin", "user", id] }),
      qc.invalidateQueries({ queryKey: ["admin", "users"] }),
    ]);
}

function AccessPanel({ user }: { user: AdminUser }) {
  const refresh = useRefresh(user.id);
  const initial = (): MembershipRow[] =>
    (user.memberships ?? []).map((m) => ({
      workspace_id: m.workspace_id,
      role_id: m.role_id ?? "",
    }));
  const [rows, setRows] = useState<MembershipRow[]>(initial);
  useEffect(() => setRows(initial()), [user]); // eslint-disable-line react-hooks/exhaustive-deps
  const dirty = JSON.stringify(rows) !== JSON.stringify(initial());
  const save = useMutation({
    mutationFn: () =>
      adminApi.setMemberships(
        user.id,
        rows.filter((r) => r.workspace_id && r.role_id),
      ),
    onSuccess: async () => {
      toast.success("Access updated — it applies on their next request");
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Panel
      title="Workspace access"
      description="The workspaces this person can open, and their role in each."
      actions={
        <Button size="sm" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
          <Save /> Save
        </Button>
      }
    >
      <MembershipEditor value={rows} onChange={setRows} />
    </Panel>
  );
}

function DetailsPanel({ user }: { user: AdminUser }) {
  const refresh = useRefresh(user.id);
  const [name, setName] = useState(user.name);
  const [email, setEmail] = useState(user.email);
  useEffect(() => {
    setName(user.name);
    setEmail(user.email);
  }, [user]);
  const save = useMutation({
    mutationFn: () => {
      const body: { name?: string; email?: string } = {};
      if (name.trim() !== user.name) body.name = name.trim();
      if (email.trim() !== user.email) body.email = email.trim();
      return adminApi.updateUser(user.id, body);
    },
    onSuccess: async () => {
      toast.success("Saved");
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const dirty = name.trim() !== user.name || email.trim() !== user.email;
  return (
    <Panel
      title="Details"
      actions={
        <Button size="sm" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
          <Save /> Save
        </Button>
      }
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor="u-name">Name</Label>
          <Input id="u-name" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="u-email">Email</Label>
          <Input
            id="u-email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </div>
      </div>
      <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-1 text-xs sm:grid-cols-4">
        <dt className="text-muted-foreground">Created</dt>
        <dd>{formatTimestamp(user.created_at)}</dd>
        <dt className="text-muted-foreground">Password changed</dt>
        <dd>{user.password_changed_at ? formatRelative(user.password_changed_at) : "never"}</dd>
      </dl>
    </Panel>
  );
}

function SignInPanel({ user, onLink }: { user: AdminUser; onLink: (l: AdminLink) => void }) {
  const refresh = useRefresh(user.id);
  const unlock = useMutation({
    mutationFn: () => adminApi.unlockUser(user.id),
    onSuccess: async () => {
      toast.success("Unlocked");
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const link = useMutation({
    mutationFn: () => adminApi.userLink(user.id),
    onSuccess: async (l) => {
      onLink(l);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const revoke = useMutation({
    mutationFn: () => adminApi.revokeUserSessions(user.id),
    onSuccess: async (r) => {
      toast.success(`Signed out of ${r.revoked} session(s)`);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Panel title="Sign-in">
      <dl className="grid grid-cols-[10rem_1fr] gap-y-1.5 text-sm">
        <dt className="text-muted-foreground">Last sign-in</dt>
        <dd>
          {user.last_login_at
            ? `${formatTimestamp(user.last_login_at)} (${formatRelative(user.last_login_at)})`
            : "Never"}
        </dd>
        <dt className="text-muted-foreground">Failed attempts</dt>
        <dd>{user.failed_logins}</dd>
        <dt className="text-muted-foreground">Active sessions</dt>
        <dd>{user.active_sessions ?? 0}</dd>
        <dt className="text-muted-foreground">Outstanding link</dt>
        <dd>
          {user.pending_link
            ? `${user.pending_link.kind} link, expires ${formatRelative(user.pending_link.expires_at)}`
            : "None"}
        </dd>
        {user.locked && (
          <>
            <dt className="text-muted-foreground">Locked until</dt>
            <dd className="text-red-400">{formatTimestamp(user.locked_until)}</dd>
          </>
        )}
      </dl>
      <div className="mt-4 flex flex-wrap gap-2">
        {user.locked && (
          <Button
            size="sm"
            variant="outline"
            disabled={unlock.isPending}
            onClick={() => unlock.mutate()}
          >
            <Unlock /> Unlock
          </Button>
        )}
        <Button size="sm" variant="outline" disabled={link.isPending} onClick={() => link.mutate()}>
          <Link2 /> {user.status === "invited" ? "New invite link" : "Password reset link"}
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={revoke.isPending || !user.active_sessions}
          onClick={() => revoke.mutate()}
        >
          <LogOut /> Sign out everywhere
        </Button>
      </div>
    </Panel>
  );
}

function DangerPanel({ user }: { user: AdminUser }) {
  const refresh = useRefresh(user.id);
  const navigate = useNavigate();
  const [confirmDisable, setConfirmDisable] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [typed, setTyped] = useState("");
  const disabled = user.status === "disabled";
  const toggle = useMutation({
    mutationFn: () => (disabled ? adminApi.enableUser(user.id) : adminApi.disableUser(user.id)),
    onSuccess: async () => {
      toast.success(disabled ? "User enabled" : "User disabled");
      setConfirmDisable(false);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const del = useMutation({
    mutationFn: () => adminApi.deleteUser(user.id),
    onSuccess: async () => {
      toast.success("User deleted");
      await refresh();
      void navigate({ to: "/admin/users" });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Panel title="Danger zone" className="border-red-500/30">
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={() => (disabled ? toggle.mutate() : setConfirmDisable(true))}
        >
          <Power /> {disabled ? "Enable" : "Disable"}
        </Button>
        <Button
          size="sm"
          variant="outline"
          className="text-red-400"
          onClick={() => setDeleting(true)}
        >
          <Trash2 /> Delete
        </Button>
      </div>
      <Confirm
        open={confirmDisable}
        onOpenChange={setConfirmDisable}
        title={`Disable ${user.email}?`}
        description="They are signed out and cannot sign in until enabled again. Their work stays."
        confirmLabel="Disable"
        destructive
        pending={toggle.isPending}
        onConfirm={() => toggle.mutate()}
      />
      <Confirm
        open={deleting}
        onOpenChange={(o) => {
          setDeleting(o);
          setTyped("");
        }}
        title={`Delete ${user.email}?`}
        description={
          <div className="space-y-2">
            <p>This removes their account and memberships. It cannot be undone.</p>
            <Input
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              placeholder={user.email}
            />
            {typed && typed !== user.email && (
              <p className="text-xs text-red-400">Type the email exactly to confirm.</p>
            )}
          </div>
        }
        confirmLabel="Delete"
        destructive
        pending={del.isPending}
        onConfirm={() => {
          if (typed === user.email) del.mutate();
          else toast.error("Type the email exactly to confirm.");
        }}
      />
    </Panel>
  );
}

function UserDetailPage() {
  const { id } = Route.useParams();
  const q = useQuery({ queryKey: ["admin", "user", id], queryFn: () => adminApi.user(id) });
  const [link, setLink] = useState<AdminLink | null>(null);
  usePageCrumbs(
    q.data
      ? [{ label: "Users", to: "/admin/users" }, { label: q.data.name || q.data.email }]
      : null,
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
  const u = q.data;
  return (
    <AdminPage className="max-w-4xl">
      <Link
        to="/admin/users"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> Users
      </Link>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-2">
            {u.name || u.email}{" "}
            <UserStatusBadge
              status={u.status}
              locked={u.locked}
              mustChange={u.must_change_password}
            />
          </span>
        }
        description={u.email}
      />
      <AccessPanel user={u} />
      <DetailsPanel user={u} />
      <SignInPanel user={u} onLink={setLink} />
      {!!u.activity?.length && (
        <Panel title="Recent activity">
          <ul className="divide-y divide-border">
            {u.activity.map((ev) => (
              <li key={ev.id}>
                <Link
                  to="/admin/audit/$eventId"
                  params={{ eventId: String(ev.id) }}
                  className="flex items-center gap-2 py-1.5 text-sm hover:text-primary"
                >
                  <OutcomeDot outcome={ev.outcome} />
                  <span className="min-w-0 flex-1 truncate">
                    <span className="text-muted-foreground">{ev.actor_email ?? ev.actor_kind}</span>{" "}
                    {describeAction(ev.action)}
                  </span>
                  <span className="text-xs text-muted-foreground">{formatRelative(ev.at)}</span>
                </Link>
              </li>
            ))}
          </ul>
        </Panel>
      )}
      <DangerPanel user={u} />
      <LinkDialog link={link} onClose={() => setLink(null)} />
    </AdminPage>
  );
}
