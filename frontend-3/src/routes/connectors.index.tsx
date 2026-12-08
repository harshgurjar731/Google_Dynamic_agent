/**
 * `/connectors`: the connectors (directory and custom), registering a custom MCP connector, and bulk
 * delete. Directory connectors belong to the connector directory and cannot be deleted, so they are
 * not selectable.
 */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Plug, Plus } from "lucide-react";

import { connectorsApi } from "@/api";
import { QK } from "@/api/queryKeys";
import { ConnectorCard } from "@/components/connectors/ConnectorCard";
import { RegisterMcpConnectorDialog } from "@/components/connectors/RegisterMcpConnectorDialog";
import { BulkActionBar, SelectableItem } from "@/components/shared/BulkSelection";
import { PageHeader } from "@/components/shared/PageHeader";
import { SortSelect } from "@/components/shared/SortSelect";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { useBulkDelete, useBulkSelection } from "@/lib/bulkSelection";
import { useAllowed } from "@/lib/policy";
import { applySort, standardSorts, useSortKey } from "@/lib/sorting";
import type { Connector } from "@/types";

export const Route = createFileRoute("/connectors/")({
  head: () => ({ meta: [{ title: "Connectors — Agentic AI Design Patterns" }] }),
  component: ConnectorsIndexPage,
});

const SORTS = standardSorts<Connector>(
  (c) => c.name,
  (c) => c.created_at,
);
const getId = (c: Connector) => c.id;
const getLabel = (c: Connector) => c.name;
const deletable = (c: Connector) => !c.is_directory;

export function visibilityLabel(v: Connector["visibility"]): string {
  return v === "private" ? "Private" : v === "shared_workspace" ? "This workspace" : "Everyone";
}

function ConnectorsIndexPage() {
  const navigate = useNavigate();
  const allowed = useAllowed();
  const q = useQuery({ queryKey: QK.connectors(), queryFn: () => connectorsApi.list() });
  const [sort, setSort] = useSortKey("connectors");
  const [createOpen, setCreateOpen] = useState(false);
  const list = useMemo(() => applySort(q.data ?? [], SORTS, sort), [q.data, sort]);
  const canCreate = allowed("POST", "/api/connectors");
  const canDelete = allowed("DELETE", "/api/connectors/x");
  const selection = useBulkSelection(list, getId, deletable, getLabel, canDelete);
  const bulk = useBulkDelete({
    noun: "connector",
    deleteOne: connectorsApi.remove,
    invalidate: [QK.connectors()],
    selection,
  });

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Integrations"
        title="Connectors"
        description="Manage MCP connectors registered with the platform."
        actions={
          canCreate && (
            <Button onClick={() => setCreateOpen(true)}>
              <Plus /> Register connector
            </Button>
          )
        }
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <BulkActionBar
          selection={selection}
          noun="connector"
          onDelete={bulk.run}
          deleting={bulk.running}
        />
        <SortSelect options={SORTS} value={sort} onChange={setSort} />
      </div>
      {q.isLoading ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-36" />
          ))}
        </div>
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : list.length === 0 ? (
        <EmptyState
          icon={<Plug />}
          title="No connectors found"
          description="Register an MCP server to give agents its tools."
        />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {list.map((c) => (
            <SelectableItem key={c.id} selection={selection} id={c.id} item={c}>
              <ConnectorCard
                connector={c}
                onOpen={() => void navigate({ to: "/connectors/$id", params: { id: c.id } })}
                actions={
                  <span className="text-[11px] text-muted-foreground">
                    {visibilityLabel(c.visibility)}
                  </span>
                }
              />
            </SelectableItem>
          ))}
        </div>
      )}
      <RegisterMcpConnectorDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        onSaved={(c) => void navigate({ to: "/connectors/$id", params: { id: c.id } })}
      />
    </div>
  );
}
