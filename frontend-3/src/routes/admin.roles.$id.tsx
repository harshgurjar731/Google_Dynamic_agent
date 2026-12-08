/**
 * `/admin/roles/$id`: the role editor. `new` creates a custom role (optionally copied from another);
 * otherwise it edits one. System roles are read-only (the server enforces it). Deleting a role that
 * members hold moves them to another role first.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ChevronLeft, Copy, Lock, Save, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { adminApi, type PermissionDef } from "@/api/auth";
import { errorMessage } from "@/api/client";
import { AdminPage, Chip, PageHeader, Panel } from "@/components/admin/parts";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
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
import { Textarea } from "@/components/ui/textarea";

export const Route = createFileRoute("/admin/roles/$id")({
  head: () => ({ meta: [{ title: "Role — Admin console" }] }),
  component: RoleEditorPage,
});

function groupPermissions(perms: PermissionDef[]): Array<[string, PermissionDef[]]> {
  const groups = new Map<string, PermissionDef[]>();
  for (const p of perms) groups.set(p.group, [...(groups.get(p.group) ?? []), p]);
  return [...groups.entries()];
}

function DeleteRoleDialog({
  open,
  onOpenChange,
  roleId,
  members,
  others,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  roleId: string;
  members: number;
  others: Array<{ id: string; name: string }>;
}) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [target, setTarget] = useState("");
  const del = useMutation({
    mutationFn: () => adminApi.deleteRole(roleId, members ? target : undefined),
    onSuccess: async () => {
      toast.success("Role deleted");
      await qc.invalidateQueries({ queryKey: ["admin", "roles"] });
      void navigate({ to: "/admin/roles" });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete this role?</DialogTitle>
          <DialogDescription>
            {members
              ? `${members} membership${members === 1 ? "" : "s"} use this role. Choose the role to move them to.`
              : "No one has this role."}
          </DialogDescription>
        </DialogHeader>
        {members > 0 && (
          <Select value={target} onValueChange={setTarget}>
            <SelectTrigger>
              <SelectValue placeholder="Move members to…" />
            </SelectTrigger>
            <SelectContent>
              {others.map((r) => (
                <SelectItem key={r.id} value={r.id}>
                  {r.name}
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
            variant="destructive"
            disabled={del.isPending || (members > 0 && !target)}
            onClick={() => del.mutate()}
          >
            <Trash2 /> Delete
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function RoleEditorPage() {
  const { id } = Route.useParams();
  const isNew = id === "new";
  const qc = useQueryClient();
  const navigate = useNavigate();
  const role = useQuery({
    queryKey: ["admin", "roles", id],
    queryFn: () => adminApi.role(id),
    enabled: !isNew,
  });
  const perms = useQuery({ queryKey: ["admin", "permissions"], queryFn: adminApi.permissions });
  const roles = useQuery({ queryKey: ["admin", "roles"], queryFn: adminApi.roles });

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [granted, setGranted] = useState<Set<string>>(new Set());
  const [deleteOpen, setDeleteOpen] = useState(false);

  useEffect(() => {
    if (!role.data) return;
    setName(role.data.name);
    setDescription(role.data.description);
    setGranted(new Set(role.data.permissions));
  }, [role.data]);

  const readOnly = !!role.data?.system;
  const groups = useMemo(() => groupPermissions(perms.data?.permissions ?? []), [perms.data]);

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: name.trim(),
        description: description.trim(),
        permissions: [...granted],
      };
      return isNew ? adminApi.createRole(body) : adminApi.updateRole(id, body);
    },
    onSuccess: async (r) => {
      toast.success(isNew ? `Role “${r.name}” created` : "Saved");
      await qc.invalidateQueries({ queryKey: ["admin", "roles"] });
      if (isNew) void navigate({ to: "/admin/roles/$id", params: { id: r.id }, replace: true });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const copyFrom = (roleId: string) => {
    const src = roles.data?.find((r) => r.id === roleId);
    if (!src) return;
    setGranted(new Set(src.permissions));
    if (!name.trim()) setName(`${src.name} (copy)`);
  };

  const toggle = (key: string, on: boolean) =>
    setGranted((g) => {
      const next = new Set(g);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });

  if (!isNew && role.isLoading)
    return (
      <AdminPage>
        <Skeleton className="h-96" />
      </AdminPage>
    );
  if (!isNew && !role.data)
    return (
      <AdminPage>
        <ErrorState error={role.error} onRetry={() => void role.refetch()} />
      </AdminPage>
    );

  return (
    <AdminPage className="max-w-4xl">
      <Link
        to="/admin/roles"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> Roles
      </Link>
      <PageHeader
        title={
          <span className="flex items-center gap-2">
            {readOnly && <Lock className="h-5 w-5 text-muted-foreground" />}
            {isNew ? "New role" : role.data?.name}
          </span>
        }
        description={
          readOnly
            ? "A built-in role. It cannot be changed; copy it into a new role instead."
            : `${granted.size} of ${perms.data?.permissions.length ?? 0} permissions${role.data ? ` · ${role.data.members} member${role.data.members === 1 ? "" : "s"}` : ""}`
        }
        actions={
          <div className="flex gap-2">
            {!isNew && !readOnly && (
              <Button
                variant="outline"
                className="text-red-400"
                onClick={() => setDeleteOpen(true)}
              >
                <Trash2 /> Delete
              </Button>
            )}
            {!readOnly && (
              <Button disabled={save.isPending || !name.trim()} onClick={() => save.mutate()}>
                <Save /> {isNew ? "Create role" : "Save"}
              </Button>
            )}
          </div>
        }
      />

      {!readOnly && (
        <Panel>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="role-name">Name</Label>
              <Input id="role-name" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label>Copy permissions from</Label>
              <Select value="" onValueChange={copyFrom}>
                <SelectTrigger>
                  <SelectValue placeholder="Pick a role…" />
                </SelectTrigger>
                <SelectContent>
                  {(roles.data ?? [])
                    .filter((r) => r.id !== id)
                    .map((r) => (
                      <SelectItem key={r.id} value={r.id}>
                        <Copy className="mr-1 inline h-3 w-3" /> {r.name}
                      </SelectItem>
                    ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1 md:col-span-2">
              <Label htmlFor="role-desc">Description</Label>
              <Textarea
                id="role-desc"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="min-h-[60px]"
              />
            </div>
          </div>
        </Panel>
      )}

      {perms.isLoading ? (
        <Skeleton className="h-64" />
      ) : (
        groups.map(([group, list]) => {
          const on = list.filter((p) => granted.has(p.key)).length;
          return (
            <Panel
              key={group}
              title={group}
              actions={
                !readOnly && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-7 text-xs"
                    onClick={() => list.forEach((p) => toggle(p.key, on < list.length))}
                  >
                    {on < list.length ? "Grant all" : "Clear"}
                  </Button>
                )
              }
            >
              <ul className="grid gap-2 md:grid-cols-2">
                {list.map((p) => (
                  <li key={p.key}>
                    <label className="flex cursor-pointer items-start gap-2.5 rounded-md p-1.5 hover:bg-muted/30">
                      <Checkbox
                        checked={granted.has(p.key)}
                        disabled={readOnly}
                        onCheckedChange={(c) => toggle(p.key, c === true)}
                        className="mt-0.5"
                      />
                      <span className="min-w-0">
                        <span className="flex items-center gap-1.5 text-sm">
                          {p.label}
                          {p.shared && <Chip className="text-[10px]">shared</Chip>}
                        </span>
                        <span className="block text-xs text-muted-foreground">{p.description}</span>
                        <span className="block font-mono text-[10px] text-muted-foreground/70">
                          {p.key}
                        </span>
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            </Panel>
          );
        })
      )}

      {role.data && (
        <DeleteRoleDialog
          open={deleteOpen}
          onOpenChange={setDeleteOpen}
          roleId={id}
          members={role.data.members}
          others={(roles.data ?? []).filter((r) => r.id !== id)}
        />
      )}
    </AdminPage>
  );
}
