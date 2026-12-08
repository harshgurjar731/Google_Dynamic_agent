/** `/admin/logs/$workspaceId/$traceId`: one activity trace, viewed by an admin (non-nested route). */
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Building2, User } from "lucide-react";

import { adminApi, type ActivityTrace } from "@/api/auth";
import { AdminPage } from "@/components/admin/parts";
import { TraceDetailPage } from "@/components/observability/TraceDetailPage";

export const Route = createFileRoute("/admin/logs_/$workspaceId/$traceId")({
  head: () => ({ meta: [{ title: "Activity — Admin console" }] }),
  component: ActivityTracePage,
});

function WhoAndWhere({ data }: { data: ActivityTrace }) {
  const a = data.actor;
  return (
    <div className="flex flex-wrap items-center gap-4 rounded-lg border border-border bg-card px-4 py-2.5 text-sm">
      <span className="flex items-center gap-1.5">
        <User className="h-4 w-4 text-muted-foreground" />
        {!a ? (
          <span className="text-muted-foreground">No one (a system action)</span>
        ) : "ref" in a ? (
          <span className="text-muted-foreground">{a.ref} — the account no longer exists</span>
        ) : a.kind === "user" ? (
          <Link to="/admin/users/$id" params={{ id: a.id }} className="hover:underline">
            {a.name || a.email}
          </Link>
        ) : (
          <span>
            {a.name || a.email} <span className="text-xs text-muted-foreground">(admin)</span>
          </span>
        )}
      </span>
      <span className="flex items-center gap-1.5">
        <Building2 className="h-4 w-4 text-muted-foreground" />
        <Link
          to="/admin/workspaces/$id"
          params={{ id: data.workspace.id }}
          className="hover:underline"
        >
          {data.workspace.name}
        </Link>
      </span>
    </div>
  );
}

function ActivityTracePage() {
  const { workspaceId, traceId } = Route.useParams();
  const key = ["admin", "logs", "trace", workspaceId, traceId];
  // Shares the cache entry with TraceDetailPage's query, so the header needs no second request.
  const data = useQuery({
    queryKey: key,
    queryFn: () => adminApi.activityTrace(workspaceId, traceId),
    enabled: false,
  }).data;
  return (
    <AdminPage>
      {data && <WhoAndWhere data={data} />}
      <TraceDetailPage
        queryKey={key}
        load={() => adminApi.activityTrace(workspaceId, traceId)}
        crumbs={[{ label: "Activity logs", to: "/admin/logs" }, { label: traceId.slice(0, 12) }]}
      />
    </AdminPage>
  );
}
