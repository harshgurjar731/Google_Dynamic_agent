/**
 * `/admin/audit/$eventId`: one audit event — its fields, the subjects it is about, related events
 * and the raw event. `audit_` keeps it out of the `/admin/audit` layout (non-nested route).
 */
import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { adminApi, type AuditEvent, type AuditEventDetail, type AuditSubject } from "@/api/auth";
import { AdminPage, describeAction, OutcomeDot, PageHeader, Panel } from "@/components/admin/parts";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import { CodeBlock } from "@/components/shared/CodeBlock";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { formatRelative, formatTimestamp } from "@/lib/status";

export const Route = createFileRoute("/admin/audit_/$eventId")({
  head: () => ({ meta: [{ title: "Audit event — Admin console" }] }),
  component: AuditEventPage,
});

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-sm break-words">{children ?? "—"}</dd>
    </div>
  );
}

export function Fields({ children }: { children: ReactNode }) {
  return <dl className="grid grid-cols-[8rem_1fr] gap-x-4 gap-y-2">{children}</dl>;
}

/** A link to the user, admin, workspace or role the event names. */
export function SubjectLink({
  kind,
  id,
  subject,
}: {
  kind: string | null;
  id: string | null;
  subject: AuditSubject | null;
}) {
  if (!id) return <span className="text-muted-foreground">—</span>;
  const label = subject ? subject.name || subject.email || id : id;
  const gone = !subject && kind && ["user", "admin", "workspace", "role"].includes(kind);
  const to =
    kind === "user"
      ? "/admin/users/$id"
      : kind === "workspace"
        ? "/admin/workspaces/$id"
        : kind === "role"
          ? "/admin/roles/$id"
          : kind === "admin"
            ? "/admin/admins"
            : null;
  return (
    <span>
      {to && !gone ? (
        <Link to={to as never} params={{ id } as never} className="hover:underline">
          {label}
        </Link>
      ) : (
        <span>{label}</span>
      )}
      <span className="ml-1.5 text-xs text-muted-foreground">
        {kind}
        {subject?.email && subject.email !== label ? ` · ${subject.email}` : ""}
        {gone ? " · no longer exists" : ""}
      </span>
    </span>
  );
}

export function RelatedEvents({ events }: { events: AuditEvent[] }) {
  if (!events.length)
    return (
      <p className="text-sm text-muted-foreground">
        No other events by this actor or about this subject.
      </p>
    );
  return (
    <ul className="divide-y divide-border">
      {events.map((ev) => (
        <li key={ev.id}>
          <Link
            to="/admin/audit/$eventId"
            params={{ eventId: String(ev.id) }}
            className="flex items-center gap-2 py-1.5 text-sm hover:text-primary"
          >
            <OutcomeDot outcome={ev.outcome} />
            <span className="min-w-0 flex-1 truncate">
              <span className="text-muted-foreground">
                {ev.actor_email ?? ev.actor_kind ?? "system"}
              </span>{" "}
              {describeAction(ev.action)}
            </span>
            <span className="shrink-0 text-xs text-muted-foreground">{formatRelative(ev.at)}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** The event as stored, without the resolved subjects and neighbours. */
export function rawEvent(e: AuditEventDetail): AuditEvent {
  const { actor: _a, target: _t, related: _r, older_id: _o, newer_id: _n, ...raw } = e;
  return raw;
}

function AuditEventPage() {
  const { eventId } = Route.useParams();
  const q = useQuery({
    queryKey: ["admin", "audit", "event", eventId],
    queryFn: () => adminApi.auditEvent(eventId),
  });
  usePageCrumbs([{ label: "Audit log", to: "/admin/audit" }, { label: `Event ${eventId}` }]);

  if (q.isLoading)
    return (
      <AdminPage>
        <Skeleton className="h-64" />
      </AdminPage>
    );
  if (!q.data)
    return (
      <AdminPage>
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      </AdminPage>
    );
  const e = q.data;
  return (
    <AdminPage className="max-w-4xl">
      <Link
        to="/admin/audit"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> Audit log
      </Link>
      <PageHeader
        title={
          <span className="flex items-center gap-2">
            <OutcomeDot outcome={e.outcome} /> {describeAction(e.action)}
          </span>
        }
        description={`${formatTimestamp(e.at)} · ${formatRelative(e.at)}`}
        actions={
          <div className="flex gap-1">
            <Button size="sm" variant="outline" disabled={!e.newer_id} asChild={!!e.newer_id}>
              {e.newer_id ? (
                <Link to="/admin/audit/$eventId" params={{ eventId: String(e.newer_id) }}>
                  <ChevronLeft /> Newer
                </Link>
              ) : (
                <span>
                  <ChevronLeft /> Newer
                </span>
              )}
            </Button>
            <Button size="sm" variant="outline" disabled={!e.older_id} asChild={!!e.older_id}>
              {e.older_id ? (
                <Link to="/admin/audit/$eventId" params={{ eventId: String(e.older_id) }}>
                  Older <ChevronRight />
                </Link>
              ) : (
                <span>
                  Older <ChevronRight />
                </span>
              )}
            </Button>
          </div>
        }
      />
      <Panel title="Event">
        <Fields>
          <Field label="Action">
            <span className="font-mono text-xs">{e.action}</span>
          </Field>
          <Field label="Outcome">{e.outcome ?? "ok"}</Field>
          <Field label="Actor">
            {e.actor_kind === "system" ? (
              "The platform"
            ) : (
              <SubjectLink kind={e.actor_kind} id={e.actor_id} subject={e.actor} />
            )}
            {!e.actor_id && e.actor_email ? <span className="text-sm">{e.actor_email}</span> : null}
          </Field>
          <Field label="Target">
            <SubjectLink kind={e.target_type} id={e.target_id} subject={e.target} />
          </Field>
          <Field label="Workspace">
            {e.workspace_id ? (
              <Link
                to="/admin/workspaces/$id"
                params={{ id: e.workspace_id }}
                className="hover:underline"
              >
                {e.workspace_id}
              </Link>
            ) : null}
          </Field>
          <Field label="IP address">
            {e.ip ? <span className="font-mono text-xs">{e.ip}</span> : null}
          </Field>
        </Fields>
        {e.detail && Object.keys(e.detail).length > 0 && (
          <div className="mt-4">
            <p className="mb-1 text-xs text-muted-foreground">Detail</p>
            <CodeBlock code={JSON.stringify(e.detail, null, 2)} maxHeight={260} />
          </div>
        )}
      </Panel>
      <Panel title="Related events">
        <RelatedEvents events={e.related} />
      </Panel>
      <Panel title="Raw event">
        <CodeBlock code={JSON.stringify(rawEvent(e), null, 2)} language="json" maxHeight={320} />
      </Panel>
    </AdminPage>
  );
}
