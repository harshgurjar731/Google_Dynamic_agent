/** `/processes`: the industries of the process knowledge tree — add an industry, import recommendations. */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Factory, FileUp, Plus } from "lucide-react";

import { processesApi, type IndustryCard } from "@/api/processes";
import { QK } from "@/api/queryKeys";
import { NodeFormDialog } from "@/components/processes/NodeFormDialog";
import { RecommendationImportDialog } from "@/components/processes/RecommendationImportDialog";
import { PageHeader } from "@/components/shared/PageHeader";
import { SortSelect } from "@/components/shared/SortSelect";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { useAllowed } from "@/lib/policy";
import { applySort, byNumber, byText, useSortKey, type SortOption } from "@/lib/sorting";

export const Route = createFileRoute("/processes/")({
  head: () => ({ meta: [{ title: "Processes — Agentic AI Design Patterns" }] }),
  component: ProcessesIndexPage,
});

const SORTS: SortOption<IndustryCard>[] = [
  { key: "name-asc", label: "Name A–Z", compare: byText((i) => i.label, "asc") },
  { key: "name-desc", label: "Name Z–A", compare: byText((i) => i.label, "desc") },
  { key: "processes", label: "Most processes", compare: byNumber((i) => i.processes, "desc") },
  { key: "documents", label: "Most documents", compare: byNumber((i) => i.documents ?? 0, "desc") },
];

function IndustryCardView({ industry }: { industry: IndustryCard }) {
  return (
    <Link
      to="/processes/$industryId"
      params={{ industryId: industry.id }}
      className="flex flex-col gap-2 rounded-xl border border-border bg-card/60 p-4 transition-colors hover:border-primary/50"
    >
      <div className="flex items-center gap-2.5">
        <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary/15 text-primary">
          <Factory className="h-4 w-4" />
        </span>
        <p className="truncate font-medium">{industry.label}</p>
      </div>
      {industry.definition && (
        <p className="line-clamp-2 text-xs text-muted-foreground">{industry.definition}</p>
      )}
      <div className="mt-auto flex flex-wrap gap-1.5">
        <Badge variant="outline">
          {industry.domains} domain{industry.domains === 1 ? "" : "s"}
        </Badge>
        <Badge variant="outline">
          {industry.processes} process{industry.processes === 1 ? "" : "es"}
        </Badge>
        {!!industry.documents && <Badge variant="outline">{industry.documents} documents</Badge>}
      </div>
    </Link>
  );
}

function ProcessesIndexPage() {
  const navigate = useNavigate();
  const allowed = useAllowed();
  const canManage = allowed("POST", "/api/processes/concepts");
  const q = useQuery({ queryKey: QK.processIndustries(), queryFn: processesApi.industries });
  const [sort, setSort] = useSortKey("processes");
  const [adding, setAdding] = useState(false);
  const [importing, setImporting] = useState(false);
  const list = useMemo(() => applySort(q.data ?? [], SORTS, sort), [q.data, sort]);

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Knowledge"
        title="Processes"
        description="Industry › domain › subdomain › process: the documented processes plans follow, each with its own documents and templates."
        actions={
          canManage && (
            <div className="flex gap-2">
              <Button variant="outline" onClick={() => setImporting(true)}>
                <FileUp /> Import recommendations
              </Button>
              <Button onClick={() => setAdding(true)}>
                <Plus /> Add an industry
              </Button>
            </div>
          )
        }
      />
      <div className="flex justify-end">
        <SortSelect options={SORTS} value={sort} onChange={setSort} />
      </div>
      {q.isLoading ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-32" />
          ))}
        </div>
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : list.length === 0 ? (
        <EmptyState
          icon={<Factory />}
          title="No industries yet"
          description="Add an industry, then its domains and processes."
        />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {list.map((i) => (
            <IndustryCardView key={i.id} industry={i} />
          ))}
        </div>
      )}
      <NodeFormDialog
        open={adding}
        onOpenChange={setAdding}
        create={{ level: "industry", parentId: null }}
        onSaved={(c) =>
          c && void navigate({ to: "/processes/$industryId", params: { industryId: c.id } })
        }
      />
      <RecommendationImportDialog open={importing} onOpenChange={setImporting} />
    </div>
  );
}
