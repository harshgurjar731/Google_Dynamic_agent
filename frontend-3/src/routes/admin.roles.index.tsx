/** `/admin/roles`: the system and custom roles with their permission and member counts. */
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Lock, Plus, ShieldCheck } from "lucide-react";

import { adminApi, type AdminRole } from "@/api/auth";
import { AdminPage, Chip, PageHeader, Panel } from "@/components/admin/parts";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";

export const Route = createFileRoute("/admin/roles/")({
  head: () => ({ meta: [{ title: "Roles — Admin console" }] }),
  component: RolesPage,
});

function RoleGroup({
  title,
  description,
  roles,
  total,
}: {
  title: string;
  description: string;
  roles: AdminRole[];
  total: number;
}) {
  return (
    <Panel title={title} description={description}>
      {roles.length === 0 ? (
        <p className="text-sm text-muted-foreground">None yet.</p>
      ) : (
        <ul className="divide-y divide-border">
          {roles.map((r) => (
            <li key={r.id}>
              <Link
                to="/admin/roles/$id"
                params={{ id: r.id }}
                className="flex items-center gap-3 py-2.5 hover:text-primary"
              >
                {r.system ? (
                  <Lock className="h-4 w-4 shrink-0 text-muted-foreground" />
                ) : (
                  <ShieldCheck className="h-4 w-4 shrink-0 text-primary" />
                )}
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium">{r.name}</p>
                  {r.description && (
                    <p className="truncate text-xs text-muted-foreground">{r.description}</p>
                  )}
                </div>
                <Chip>
                  {r.permissions.length}/{total} permissions
                </Chip>
                <Chip>
                  {r.members} member{r.members === 1 ? "" : "s"}
                </Chip>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

function RolesPage() {
  const roles = useQuery({ queryKey: ["admin", "roles"], queryFn: adminApi.roles });
  const perms = useQuery({ queryKey: ["admin", "permissions"], queryFn: adminApi.permissions });
  const total = perms.data?.permissions.length ?? 0;
  const list = roles.data ?? [];
  return (
    <AdminPage>
      <PageHeader
        title="Roles"
        description="A role is a set of permissions a member has in a workspace. System roles are built in and cannot be changed."
        actions={
          <Button asChild>
            <Link to="/admin/roles/$id" params={{ id: "new" }}>
              <Plus /> New role
            </Link>
          </Button>
        }
      />
      {roles.isLoading ? (
        <Skeleton className="h-64" />
      ) : roles.error ? (
        <ErrorState error={roles.error} onRetry={() => void roles.refetch()} />
      ) : (
        <>
          <RoleGroup
            title="System roles"
            description="Built in; copy one to start a custom role."
            roles={list.filter((r) => r.system)}
            total={total}
          />
          <RoleGroup
            title="Custom roles"
            description="Made by admins for this platform."
            roles={list.filter((r) => !r.system)}
            total={total}
          />
        </>
      )}
    </AdminPage>
  );
}
