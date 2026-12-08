/** `/admin/audit`: the audit log of account and administration actions, with filters and paging. */
import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { adminApi } from "@/api/auth";
import {
  AdminPage,
  describeAction,
  OutcomeDot,
  PageHeader,
  Panel,
  useWorkspacesAndRoles,
} from "@/components/admin/parts";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { PROVIDER } from "@/lib/provider";
import { formatTimestamp } from "@/lib/status";

export const Route = createFileRoute("/admin/audit")({
  head: () => ({ meta: [{ title: "Audit log — Admin console" }] }),
  component: AuditPage,
});

const PAGE = 50;
const ALL = "__all__";

function AuditPage() {
  const { workspaces } = useWorkspacesAndRoles();
  const [category, setCategory] = useState(ALL);
  const [action, setAction] = useState("");
  const [actor, setActor] = useState("");
  const [workspace, setWorkspace] = useState(ALL);
  const [offset, setOffset] = useState(0);

  const params = {
    limit: PAGE,
    offset,
    ...(category === "auth" ? { action: "auth" } : action.trim() ? { action: action.trim() } : {}),
    ...(actor.trim() ? { actor: actor.trim() } : {}),
    ...(workspace !== ALL ? { workspace_id: workspace } : {}),
  };
  const q = useQuery({
    queryKey: ["admin", "audit", params],
    queryFn: () => adminApi.audit(params),
    placeholderData: keepPreviousData,
  });
  const reset =
    <T,>(set: (v: T) => void) =>
    (v: T) => {
      set(v);
      setOffset(0);
    };

  const total = q.data?.total ?? 0;
  return (
    <AdminPage>
      <PageHeader
        title="Audit log"
        description={`Every sign-in, account and administration change. Sign-ins are recorded only here: they are never sent to ${PROVIDER.observability}.`}
      />
      <div className="flex flex-wrap gap-2">
        <Select value={category} onValueChange={reset(setCategory)}>
          <SelectTrigger className="h-9 w-48">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All actions</SelectItem>
            <SelectItem value="auth">Sign-ins and sessions</SelectItem>
          </SelectContent>
        </Select>
        {category === ALL && (
          <Input
            className="h-9 w-52 font-mono text-xs"
            placeholder="Exact action, e.g. user_create"
            value={action}
            onChange={(e) => reset(setAction)(e.target.value)}
          />
        )}
        <Input
          className="h-9 w-56"
          placeholder="Actor email or id"
          value={actor}
          onChange={(e) => reset(setActor)(e.target.value)}
        />
        <Select value={workspace} onValueChange={reset(setWorkspace)}>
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
      </div>

      {q.isLoading ? (
        <Skeleton className="h-96" />
      ) : !q.data ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : q.data.items.length === 0 ? (
        <EmptyState title="No events" description="Nothing matches these filters." />
      ) : (
        <Panel>
          <ul className="divide-y divide-border">
            {q.data.items.map((ev) => (
              <li key={ev.id}>
                <Link
                  to="/admin/audit/$eventId"
                  params={{ eventId: String(ev.id) }}
                  className="flex items-center gap-3 py-2 text-sm hover:text-primary"
                >
                  <OutcomeDot outcome={ev.outcome} />
                  <span className="w-40 shrink-0 text-xs text-muted-foreground tabular-nums">
                    {formatTimestamp(ev.at)}
                  </span>
                  <span className="min-w-0 flex-1 truncate">
                    <span className="text-muted-foreground">
                      {ev.actor_email ?? ev.actor_kind ?? "system"}
                    </span>{" "}
                    {describeAction(ev.action)}
                    {ev.target_type && (
                      <span className="text-muted-foreground"> · {ev.target_type}</span>
                    )}
                  </span>
                  <span className="hidden shrink-0 font-mono text-[11px] text-muted-foreground sm:inline">
                    {ev.ip ?? ""}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
          <div className="mt-3 flex items-center justify-between text-xs text-muted-foreground">
            <span>
              {offset + 1}–{Math.min(offset + PAGE, total)} of {total}
            </span>
            <div className="flex gap-1">
              <Button
                size="sm"
                variant="outline"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE))}
              >
                <ChevronLeft /> Newer
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={offset + PAGE >= total}
                onClick={() => setOffset(offset + PAGE)}
              >
                Older <ChevronRight />
              </Button>
            </div>
          </div>
        </Panel>
      )}
    </AdminPage>
  );
}
