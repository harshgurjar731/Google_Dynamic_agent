/** `/admin/admins`: the platform administrators — invite, rename, disable or enable, remove, issue a sign-in link. */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { KeyRound, Link2, MoreHorizontal, Pencil, Power, Trash2, UserPlus } from "lucide-react";
import { toast } from "sonner";

import { adminApi, type AdminAccount, type AdminLink } from "@/api/auth";
import { errorMessage } from "@/api/client";
import {
  AdminPage,
  Chip,
  Confirm,
  LinkDialog,
  PageHeader,
  Panel,
  UserStatusBadge,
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
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { formatRelative } from "@/lib/status";

export const Route = createFileRoute("/admin/admins")({
  head: () => ({ meta: [{ title: "Admins — Admin console" }] }),
  component: AdminsPage,
});

const KEY = ["admin", "admins"];

function InviteAdminDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (link: AdminLink | null) => void;
}) {
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: () => adminApi.createAdmin({ email: email.trim(), name: name.trim() }),
    onSuccess: async (r) => {
      toast.success(`${r.name || r.email} added`);
      await qc.invalidateQueries({ queryKey: KEY });
      setEmail("");
      setName("");
      onOpenChange(false);
      onCreated(r.link);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Invite an admin</DialogTitle>
          <DialogDescription>
            They get full control of the platform. You send them the invite link yourself.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor="admin-email">Email</Label>
            <Input
              id="admin-email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoFocus
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="admin-name">Name (optional)</Label>
            <Input id="admin-name" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button disabled={!email.trim() || create.isPending} onClick={() => create.mutate()}>
            <UserPlus /> Invite
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function RenameDialog({ admin, onClose }: { admin: AdminAccount | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const save = useMutation({
    mutationFn: () => adminApi.updateAdmin(admin!.id, { name: name.trim() }),
    onSuccess: async () => {
      toast.success("Saved");
      await qc.invalidateQueries({ queryKey: KEY });
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={!!admin} onOpenChange={(o) => (o ? setName(admin?.name ?? "") : onClose())}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Rename {admin?.email}</DialogTitle>
        </DialogHeader>
        <Input
          value={name}
          onChange={(e) => setName(e.target.value)}
          onFocus={() => !name && setName(admin?.name ?? "")}
        />
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={save.isPending} onClick={() => save.mutate()}>
            Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function AdminsPage() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: KEY, queryFn: adminApi.admins });
  const [inviteOpen, setInviteOpen] = useState(false);
  const [link, setLink] = useState<AdminLink | null>(null);
  const [renaming, setRenaming] = useState<AdminAccount | null>(null);
  const [removing, setRemoving] = useState<AdminAccount | null>(null);

  const refresh = () => qc.invalidateQueries({ queryKey: KEY });
  const toggle = useMutation({
    mutationFn: (a: AdminAccount) =>
      adminApi.updateAdmin(a.id, { disabled: a.status !== "disabled" }),
    onSuccess: async (a) => {
      toast.success(a.status === "disabled" ? "Admin disabled" : "Admin enabled");
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const issue = useMutation({
    mutationFn: (a: AdminAccount) => adminApi.adminLink(a.id),
    onSuccess: (l) => setLink(l),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (a: AdminAccount) => adminApi.deleteAdmin(a.id),
    onSuccess: async () => {
      toast.success("Admin removed");
      setRemoving(null);
      await refresh();
    },
    // The server protects the last admin and yourself.
    onError: (e) => toast.error(errorMessage(e)),
  });

  const me = q.data?.me;
  return (
    <AdminPage>
      <PageHeader
        title="Admins"
        description="Platform administrators run the console: workspaces, users, roles and settings."
        actions={
          <Button onClick={() => setInviteOpen(true)}>
            <UserPlus /> Invite admin
          </Button>
        }
      />
      {q.isLoading ? (
        <Skeleton className="h-48" />
      ) : !q.data ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : (
        <Panel>
          <ul className="divide-y divide-border">
            {q.data.admins.map((a) => (
              <li key={a.id} className="flex flex-wrap items-center gap-3 py-2.5">
                <KeyRound className="h-4 w-4 shrink-0 text-muted-foreground" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">
                    {a.name || a.email}
                    {a.id === me && <Chip className="ml-2">you</Chip>}
                  </p>
                  <p className="truncate text-xs text-muted-foreground">
                    {a.email} ·{" "}
                    {a.last_login_at
                      ? `last signed in ${formatRelative(a.last_login_at)}`
                      : "never signed in"}
                    {a.pending_link ? " · link outstanding" : ""}
                  </p>
                </div>
                <UserStatusBadge
                  status={a.status}
                  locked={a.locked}
                  mustChange={a.must_change_password}
                />
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button size="icon" variant="ghost" className="h-8 w-8" aria-label="Actions">
                      <MoreHorizontal />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem onClick={() => setRenaming(a)}>
                      <Pencil /> Rename
                    </DropdownMenuItem>
                    <DropdownMenuItem onClick={() => issue.mutate(a)}>
                      <Link2 /> {a.status === "invited" ? "New invite link" : "Password reset link"}
                    </DropdownMenuItem>
                    {a.id !== me && (
                      <>
                        <DropdownMenuItem onClick={() => toggle.mutate(a)}>
                          <Power /> {a.status === "disabled" ? "Enable" : "Disable"}
                        </DropdownMenuItem>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem className="text-red-400" onClick={() => setRemoving(a)}>
                          <Trash2 /> Remove
                        </DropdownMenuItem>
                      </>
                    )}
                  </DropdownMenuContent>
                </DropdownMenu>
              </li>
            ))}
          </ul>
        </Panel>
      )}
      <InviteAdminDialog open={inviteOpen} onOpenChange={setInviteOpen} onCreated={setLink} />
      <RenameDialog admin={renaming} onClose={() => setRenaming(null)} />
      <LinkDialog link={link} onClose={() => setLink(null)} />
      <Confirm
        open={!!removing}
        onOpenChange={(o) => !o && setRemoving(null)}
        title={`Remove ${removing?.email ?? "this admin"}?`}
        description="They lose access to the admin console at once."
        confirmLabel="Remove"
        destructive
        pending={remove.isPending}
        onConfirm={() => removing && remove.mutate(removing)}
      />
    </AdminPage>
  );
}
