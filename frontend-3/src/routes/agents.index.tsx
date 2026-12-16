/**
 * `/agents`: Agent Studio. Agents are paged and sorted on the server; the domain filter narrows the
 * current page by each agent's `serves_domain` annotations (a chosen domain includes the domains
 * below it). The bulk selection covers the agents on this page that pass the filters.
 */
import { useMemo, useState } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Bot, ChevronLeft, ChevronRight, Plus, Tags } from "lucide-react";
import { toast } from "sonner";

import { ontologyApi } from "@/api";
import { agentsApi } from "@/api/agents";
import { QK } from "@/api/queryKeys";
import { AgentCard } from "@/components/agents/AgentCard";
import { AgentClassificationModal } from "@/components/agents/AgentClassificationModal";
import { CreateAgentModal } from "@/components/agents/CreateAgentModal";
import { DomainFilterDropdown } from "@/components/ontology/DomainFilterDropdown";
import { buildDomainTree, expandedMatchSet, intersects } from "@/components/ontology/domainTree";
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
import type { Agent } from "@/types";

export const Route = createFileRoute("/agents/")({
  head: () => ({ meta: [{ title: "Agent Studio — Agentic AI Design Patterns" }] }),
  component: AgentsIndexPage,
});

const PAGE_SIZE = 24;
const PREDICATE = "serves_domain";
const SORTS = standardSorts<Agent>(
  (a) => a.name,
  (a) => a.created_at,
);
/** The client sort keys, as the server names them. */
const SERVER_SORT: Record<string, string> = {
  newest: "newest",
  oldest: "oldest",
  "name-asc": "name",
  "name-desc": "name_desc",
};
const getId = (a: Agent) => a.id;
const getLabel = (a: Agent) => a.name;
const always = () => true;

function AgentsIndexPage() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const allowed = useAllowed();
  const [page, setPage] = useState(0);
  const [sort, setSort] = useSortKey("agents");
  const [domains, setDomains] = useState<string[]>([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [classifying, setClassifying] = useState<Agent | null>(null);
  const serverSort = SERVER_SORT[sort] ?? "newest";

  const q = useQuery({
    queryKey: QK.agentsPage(page, PAGE_SIZE, serverSort),
    queryFn: () => agentsApi.list({ page, page_size: PAGE_SIZE, sort: serverSort }),
    placeholderData: keepPreviousData,
  });
  const concepts = useQuery({
    queryKey: QK.ontologyConcepts("domain"),
    queryFn: () => ontologyApi.concepts("domain"),
    staleTime: 60_000,
  });
  const tree = useMemo(() => buildDomainTree(concepts.data ?? []), [concepts.data]);
  const items = useMemo(() => q.data?.items ?? [], [q.data]);
  const ids = items.map((a) => a.id);
  const annotations = useQuery({
    queryKey: ["ontology", "annotations", "agent", "bulk", ids],
    queryFn: () => ontologyApi.bulkAnnotations("agent", ids),
    enabled: ids.length > 0 && domains.length > 0,
    staleTime: 30_000,
  });

  const list = useMemo(() => {
    let out = items;
    if (domains.length) {
      const match = expandedMatchSet(tree, domains);
      out = out.filter((a) =>
        intersects(annotations.data?.[a.id]?.[PREDICATE] ?? a.domains ?? [], match),
      );
    }
    return applySort(out, SORTS, sort);
  }, [items, domains, tree, annotations.data, sort]);

  const canCreate = allowed("POST", "/api/agents");
  const canDelete = allowed("DELETE", "/api/agents/x");
  const canClassify = allowed("PUT", "/api/ontology/annotations");
  const selection = useBulkSelection(list, getId, always, getLabel, canDelete);
  const bulk = useBulkDelete({
    noun: "agent",
    deleteOne: agentsApi.remove,
    invalidate: [QK.agents()],
    selection,
  });
  const totalPages = Math.max(1, q.data?.total_pages ?? 1);

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Build"
        title="Agent Studio"
        description="Agents with their model, instructions, tools, libraries and guardrails. Chat with one to try it; the planner picks them for workflow steps by their domains."
        actions={
          canCreate && (
            <Button onClick={() => setCreateOpen(true)}>
              <Plus /> New agent
            </Button>
          )
        }
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <DomainFilterDropdown tree={tree} selected={domains} onChange={setDomains} />
          <BulkActionBar
            selection={selection}
            noun="agent"
            onDelete={bulk.run}
            deleting={bulk.running}
          />
        </div>
        <SortSelect
          options={SORTS}
          value={sort}
          onChange={(k) => {
            setSort(k);
            setPage(0);
          }}
        />
      </div>
      {q.isLoading || (domains.length > 0 && annotations.isLoading) ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2, 3, 4, 5].map((i) => (
            <Skeleton key={i} className="h-36" />
          ))}
        </div>
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : list.length === 0 ? (
        <EmptyState
          icon={<Bot />}
          title="No agents found"
          description={
            domains.length
              ? "No agent on this page serves the chosen domains."
              : "Create an agent, or let the planner create them when it builds a workflow."
          }
        />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {list.map((a) => (
            <SelectableItem
              key={a.id}
              selection={selection}
              id={a.id}
              item={a}
              className="group/agent relative"
            >
              <AgentCard agent={a} className="h-full" />
              {canClassify && (
                <button
                  type="button"
                  aria-label={`Classify ${a.name}`}
                  title="Domains and tier"
                  onClick={() => setClassifying(a)}
                  className="absolute right-3 bottom-3 hidden rounded p-1 text-muted-foreground group-hover/agent:block hover:bg-accent hover:text-foreground"
                >
                  <Tags className="h-3.5 w-3.5" />
                </button>
              )}
            </SelectableItem>
          ))}
        </div>
      )}
      {totalPages > 1 && (
        <div className="flex items-center justify-center gap-2 text-sm">
          <Button
            size="sm"
            variant="outline"
            disabled={page === 0}
            onClick={() => setPage((p) => p - 1)}
          >
            <ChevronLeft /> Previous
          </Button>
          <span className="text-muted-foreground tabular-nums">
            Page {page + 1} of {totalPages}
          </span>
          <Button
            size="sm"
            variant="outline"
            disabled={page + 1 >= totalPages}
            onClick={() => setPage((p) => p + 1)}
          >
            Next <ChevronRight />
          </Button>
        </div>
      )}
      <CreateAgentModal
        open={createOpen}
        onOpenChange={setCreateOpen}
        onCreate={async (body) => {
          const a = await agentsApi.create(body);
          toast.success("Agent created");
          await qc.invalidateQueries({ queryKey: QK.agents() });
          void navigate({ to: "/agents/$id", params: { id: a.id } });
          return a;
        }}
      />
      {classifying && (
        <AgentClassificationModal
          agentId={classifying.id}
          agentName={classifying.name}
          open
          onOpenChange={(o) => {
            if (!o) {
              setClassifying(null);
              void qc.invalidateQueries({ queryKey: ["ontology", "annotations", "agent"] });
            }
          }}
        />
      )}
    </div>
  );
}
