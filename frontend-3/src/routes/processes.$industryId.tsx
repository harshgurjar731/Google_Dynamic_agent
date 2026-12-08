/**
 * `/processes/$industryId`: one industry's process tree and the selected node's panel. The node is
 * kept in `?node=`. Process writes also invalidate the ontology queries (a process is a concept).
 */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ChevronLeft, Factory, FolderTree, Pencil, Plus } from "lucide-react";

import { processesApi, type ProcessConcept } from "@/api/processes";
import { QK } from "@/api/queryKeys";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import { indexTree, type ProcessIndex } from "@/components/processes/ProcessCascadePicker";
import { NodeFormDialog } from "@/components/processes/NodeFormDialog";
import { ProcessPanel } from "@/components/processes/ProcessPanel";
import { levelOf, ProcessTreeNav, type AddRequest } from "@/components/processes/ProcessTreeNav";
import { TemplateDownloadMenu } from "@/components/processes/shared";
import { SectionCard } from "@/components/shared/SectionCard";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { useAllowed } from "@/lib/policy";

export const Route = createFileRoute("/processes/$industryId")({
  head: () => ({ meta: [{ title: "Processes — Agentic AI Design Patterns" }] }),
  validateSearch: (s: Record<string, unknown>): { node?: string | undefined } => ({
    node: typeof s["node"] === "string" && s["node"] ? s["node"] : undefined,
  }),
  component: IndustryPage,
});

const CHILD: Record<string, AddRequest["level"] | undefined> = {
  domain: "subdomain",
  subdomain: "process",
  process: "subprocess",
};

/** A domain or subdomain: what it is, what sits under it, and the template its documents follow. */
function DomainPanel({
  concept,
  index,
  canManage,
  onSelect,
  onEdit,
  onAdd,
}: {
  concept: ProcessConcept;
  index: ProcessIndex;
  canManage: boolean;
  onSelect: (id: string) => void;
  onEdit: () => void;
  onAdd: (r: AddRequest) => void;
}) {
  const node = useQuery({
    queryKey: QK.processNode(concept.id),
    queryFn: () => processesApi.node(concept.id),
  });
  const kids = index.children.get(concept.id) ?? [];
  const level = levelOf(concept);
  const child = CHILD[level];
  return (
    <SectionCard
      icon={FolderTree}
      title={concept.label}
      description={node.data?.path?.map((p) => p.label).join(" › ") ?? level}
      actions={
        <div className="flex gap-1.5">
          <TemplateDownloadMenu conceptId={concept.id} />
          {canManage && (
            <Button size="sm" variant="outline" onClick={onEdit}>
              <Pencil /> Edit
            </Button>
          )}
        </div>
      }
    >
      {concept.definition && <p className="mb-3 text-sm">{concept.definition}</p>}
      {!!concept.synonyms?.length && (
        <p className="mb-3 text-xs text-muted-foreground">
          Also called: {concept.synonyms.join(", ")}
        </p>
      )}
      <div className="flex items-center justify-between">
        <p className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          Under this {level}
        </p>
        {canManage && child && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => onAdd({ level: child, parentId: concept.id })}
          >
            <Plus /> Add a {child}
          </Button>
        )}
      </div>
      {kids.length === 0 ? (
        <p className="mt-1 text-sm text-muted-foreground">Nothing yet.</p>
      ) : (
        <ul className="mt-1 divide-y divide-border">
          {kids.map((k) => (
            <li key={k.id}>
              <button
                type="button"
                onClick={() => onSelect(k.id)}
                className="flex w-full items-center gap-2 py-1.5 text-left text-sm hover:text-primary"
              >
                <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                  {levelOf(k)}
                </span>
                {k.label}
              </button>
            </li>
          ))}
        </ul>
      )}
    </SectionCard>
  );
}

function IndustryPage() {
  const { industryId } = Route.useParams();
  const { node } = Route.useSearch();
  const navigate = useNavigate({ from: "/processes/$industryId" });
  const allowed = useAllowed();
  const canManage = allowed("POST", "/api/processes/concepts");
  const tree = useQuery({ queryKey: QK.processTree(industryId), queryFn: processesApi.tree });
  const index = useMemo(() => indexTree(tree.data), [tree.data]);
  const industry = index.byId.get(industryId);
  const selected = node ? index.byId.get(node) : undefined;
  const [adding, setAdding] = useState<AddRequest | null>(null);
  const [editing, setEditing] = useState<ProcessConcept | null>(null);
  usePageCrumbs(
    industry ? [{ label: "Processes", to: "/processes" }, { label: industry.label }] : null,
  );
  const select = (id: string | undefined) => void navigate({ search: { node: id }, replace: true });

  if (tree.isLoading) return <Skeleton className="h-96" />;
  if (tree.error) return <ErrorState error={tree.error} onRetry={() => void tree.refetch()} />;
  if (!industry)
    return (
      <EmptyState
        icon={<Factory />}
        title="Industry not found"
        action={
          <Button asChild variant="outline">
            <Link to="/processes">Back to processes</Link>
          </Button>
        }
      />
    );

  return (
    <div className="space-y-5">
      <Link
        to="/processes"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> Processes
      </Link>
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-xl font-semibold">{industry.label}</h1>
        {canManage && (
          <Button size="sm" variant="ghost" onClick={() => setEditing(industry)}>
            <Pencil />
          </Button>
        )}
      </div>
      <div className="grid gap-5 lg:grid-cols-[300px_1fr]">
        <aside className="max-h-[calc(100vh-10rem)] self-start overflow-y-auto rounded-lg border border-border bg-card p-2">
          <ProcessTreeNav
            index={index}
            rootId={industryId}
            selected={node ?? null}
            onSelect={select}
            onAdd={(r) => canManage && setAdding(r)}
          />
        </aside>
        <div className="min-w-0">
          {!selected ? (
            <EmptyState
              icon={<FolderTree />}
              title="Choose a domain or process"
              description="Its documents, templates and sub-levels show here."
            />
          ) : selected.scheme_id === "process" ? (
            <ProcessPanel
              key={selected.id}
              conceptId={selected.id}
              onDeleted={() => select(undefined)}
            />
          ) : (
            <DomainPanel
              key={selected.id}
              concept={selected}
              index={index}
              canManage={canManage}
              onSelect={select}
              onEdit={() => setEditing(selected)}
              onAdd={setAdding}
            />
          )}
        </div>
      </div>
      <NodeFormDialog
        open={adding !== null}
        onOpenChange={(o) => !o && setAdding(null)}
        create={adding ? { level: adding.level, parentId: adding.parentId } : null}
        onSaved={(c) => c && select(c.id)}
      />
      <NodeFormDialog
        open={editing !== null}
        onOpenChange={(o) => !o && setEditing(null)}
        node={editing}
        onSaved={(c) => {
          if (!c && editing?.id === industryId) void navigate({ to: "/processes" });
          else if (!c) select(undefined);
        }}
      />
    </div>
  );
}
