/** `/admin`: the admin console overview — counts, health, credential problems and setup prompts. */
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import {
  Activity,
  AlertTriangle,
  Building2,
  KeyRound,
  ShieldCheck,
  UserPlus,
  Users,
} from "lucide-react";

import { adminApi } from "@/api/auth";
import {
  AdminPage,
  describeAction,
  OutcomeDot,
  PageHeader,
  Panel,
  StatCard,
} from "@/components/admin/parts";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { PROVIDER } from "@/lib/provider";
import { formatRelative } from "@/lib/status";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/admin/")({
  head: () => ({ meta: [{ title: "Overview — Admin console" }] }),
  component: AdminOverviewPage,
});

const HEALTH_TONE: Record<string, string> = {
  operational: "border-emerald-500/30 text-emerald-300",
  degraded: "border-amber-500/30 text-amber-300",
  outage: "border-red-500/30 text-red-300",
};

function NextStep({
  icon: Icon,
  title,
  body,
  to,
  action,
}: {
  icon: typeof Users;
  title: string;
  body: string;
  to: string;
  action: string;
}) {
  return (
    <div className="flex items-start gap-3 rounded-lg border border-border p-3">
      <Icon className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">{title}</p>
        <p className="mt-0.5 text-xs text-muted-foreground">{body}</p>
      </div>
      <Button asChild size="sm" variant="outline">
        <Link to={to as never}>{action}</Link>
      </Button>
    </div>
  );
}

function AdminOverviewPage() {
  const overview = useQuery({ queryKey: ["admin", "overview"], queryFn: adminApi.overview });
  const health = useQuery({
    queryKey: ["admin", "health"],
    queryFn: () => adminApi.health(),
    refetchInterval: 60_000,
  });

  if (overview.isLoading)
    return (
      <AdminPage>
        <Skeleton className="h-8 w-48" />
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
      </AdminPage>
    );
  if (!overview.data)
    return (
      <AdminPage>
        <ErrorState error={overview.error} onRetry={() => void overview.refetch()} />
      </AdminPage>
    );

  const o = overview.data;
  const invited = o.users["invited"] ?? 0;
  const steps = [
    o.workspaces <= 1 && {
      icon: Building2,
      title: "Add a workspace",
      body: `Give a team its own ${PROVIDER.credential}. The Default workspace uses the platform credentials.`,
      to: "/admin/workspaces",
      action: "Workspaces",
    },
    {
      icon: ShieldCheck,
      title: "Review roles",
      body: "Roles decide what members of a workspace can see and change.",
      to: "/admin/roles",
      action: "Roles",
    },
    o.users.total === 0 && {
      icon: UserPlus,
      title: "Invite people",
      body: "Invite users into a workspace with a role. You send them the link yourself.",
      to: "/admin/users",
      action: "Users",
    },
    o.admins < 2 && {
      icon: KeyRound,
      title: "Add a second admin",
      body: "With only one admin, a lost password locks everyone out of the console.",
      to: "/admin/admins",
      action: "Admins",
    },
  ].filter(Boolean) as Array<Parameters<typeof NextStep>[0]>;

  return (
    <AdminPage>
      <PageHeader title="Overview" description="The platform at a glance." />

      {health.data && (
        <Link
          to="/admin/health"
          className={cn(
            "flex items-center justify-between rounded-xl border bg-card px-4 py-3 text-sm",
            HEALTH_TONE[health.data.status],
          )}
        >
          <span className="flex items-center gap-2">
            <Activity className="h-4 w-4" /> {health.data.headline}
          </span>
          <span className="text-xs text-muted-foreground">Details →</span>
        </Link>
      )}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Workspaces"
          value={o.workspaces}
          icon={Building2}
          tone={o.workspaces_with_key_problems.length ? "warn" : undefined}
        />
        <StatCard
          label="Users"
          value={o.users.total}
          icon={Users}
          hint={invited ? `${invited} invited, not signed in yet` : undefined}
        />
        <StatCard
          label="Admins"
          value={o.admins}
          icon={KeyRound}
          tone={o.admins < 2 ? "warn" : undefined}
        />
        <StatCard
          label="Sign-ins (24 h)"
          value={o.sign_ins_24h}
          icon={Activity}
          hint={`${o.sign_in_failures_24h} failed · ${o.active_sessions} active sessions`}
          tone={
            o.sign_in_failures_24h > o.sign_ins_24h && o.sign_in_failures_24h > 5
              ? "bad"
              : undefined
          }
        />
      </div>

      {o.workspaces_with_key_problems.length > 0 && (
        <Panel title="Credential problems">
          <ul className="space-y-2">
            {o.workspaces_with_key_problems.map((w) => (
              <li key={w.id} className="flex items-start gap-2 text-sm">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <div className="min-w-0">
                  <Link
                    to="/admin/workspaces/$id"
                    params={{ id: w.id }}
                    className="font-medium hover:underline"
                  >
                    {w.name}
                  </Link>
                  <p className="text-xs text-muted-foreground">
                    {w.key_status === "invalid"
                      ? `Google rejected the credentials${w.key_error ? `: ${w.key_error}` : "."} Its members can't use ${PROVIDER.cloud} until the credentials are replaced.`
                      : "The credentials have not been verified yet."}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        </Panel>
      )}

      {steps.length > 0 && (
        <Panel title="Next steps">
          <div className="grid gap-2 md:grid-cols-2">
            {steps.map((s) => (
              <NextStep key={s.title} {...s} />
            ))}
          </div>
        </Panel>
      )}

      <Panel
        title="Recent activity"
        actions={
          <Link to="/admin/audit" className="text-xs text-muted-foreground hover:text-foreground">
            Audit log →
          </Link>
        }
      >
        {o.recent.length === 0 ? (
          <p className="text-sm text-muted-foreground">Nothing yet.</p>
        ) : (
          <ul className="divide-y divide-border">
            {o.recent.map((ev) => (
              <li key={ev.id}>
                <Link
                  to="/admin/audit/$eventId"
                  params={{ eventId: String(ev.id) }}
                  className="flex items-center gap-2 py-2 text-sm hover:text-primary"
                >
                  <OutcomeDot outcome={ev.outcome} />
                  <span className="min-w-0 flex-1 truncate">
                    <span className="text-muted-foreground">
                      {ev.actor_email ?? ev.actor_kind ?? "system"}
                    </span>{" "}
                    {describeAction(ev.action)}
                  </span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {formatRelative(ev.at)}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </AdminPage>
  );
}
