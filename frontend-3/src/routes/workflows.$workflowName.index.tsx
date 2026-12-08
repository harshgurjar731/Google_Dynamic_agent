/**
 * `/workflows/$workflowName`: a workflow's detail page — the graph with step details and
 * validation, the generated script, the rules that apply, recent runs, and the publish / export /
 * deploy / classify actions. Publishing registers the workflow on the workflow server; exporting
 * copies it to the workflow registry.
 *
 * The graph is laid out afresh rather than from saved positions, so nodes never overlap because of
 * positions saved for a different card size.
 */
import { useMemo, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { isAxiosError } from "axios";
import {
  Code2,
  GitBranch,
  History,
  Loader2,
  Package,
  Pencil,
  Play,
  Rocket,
  ScrollText,
  Share2,
  ShieldCheck,
  Tags,
  Wand2,
  Workflow,
} from "lucide-react";
import { toast } from "sonner";

import { executionsApi, workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { GraphCanvas } from "@/components/graph/GraphCanvas";
import { stepsToGraph } from "@/components/graph/fromDefinition";
import { layoutGraph } from "@/components/graph/layout";
import { GraphLegend } from "@/components/graph/Legend";
import { StepCatalogContext } from "@/components/graph/stepSummary";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import { WorkflowRulesPanel } from "@/components/rules/WorkflowRulesPanel";
import { CodeBlock } from "@/components/shared/CodeBlock";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { StatusPill } from "@/components/ui/StatusPill";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { DeployPackageModal } from "@/components/workflows/DeployPackageModal";
import { WorkflowHistoryPanel } from "@/components/workflows/HistoryPanel";
import { StepDetailsDialog } from "@/components/workflows/StepDetailsDialog";
import { IssueList, ValidationSummary } from "@/components/workflows/ValidationPanel";
import { DeployBadge, SourceBadge } from "@/components/workflows/WorkflowCard";
import { WorkflowClassificationModal } from "@/components/workflows/WorkflowClassificationModal";
import { useAllowed } from "@/lib/policy";
import { PROVIDER } from "@/lib/provider";
import { executionStatusIdentity, formatRelative } from "@/lib/status";
import type { WorkflowStep } from "@/types";

type DetailTab = "graph" | "script" | "rules" | "runs";
const TABS: DetailTab[] = ["graph", "script", "rules", "runs"];

export const Route = createFileRoute("/workflows/$workflowName/")({
  head: ({ params }) => ({
    meta: [{ title: `${params.workflowName} — Agentic AI Design Patterns` }],
  }),
  validateSearch: (s: Record<string, unknown>): { tab?: DetailTab } =>
    TABS.includes(s["tab"] as DetailTab) ? { tab: s["tab"] as DetailTab } : {},
  component: WorkflowDetailPage,
});

function Section({
  title,
  icon,
  actions,
  children,
}: {
  title: string;
  icon?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="space-y-3 rounded-xl border border-border bg-card/60 p-4">
      <div className="flex items-center gap-2">
        {icon && <span className="text-muted-foreground [&_svg]:h-4 [&_svg]:w-4">{icon}</span>}
        <h2 className="text-sm font-semibold">{title}</h2>
        {actions && <div className="ml-auto flex items-center gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

function RecentRuns({ name }: { name: string }) {
  const q = useQuery({
    queryKey: ["workflow", name, "executions"],
    queryFn: () => executionsApi.list({ workflow_identifier: name, page_size: 15 }),
  });
  if (q.isLoading) return <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />;
  if (q.isError)
    return (
      <ErrorState title="Could not load runs" error={q.error} onRetry={() => void q.refetch()} />
    );
  const runs = q.data?.executions ?? [];
  if (!runs.length) return <p className="text-sm text-muted-foreground">No runs yet.</p>;
  return (
    <ul className="divide-y divide-border/60">
      {runs.map((r) => (
        <li key={r.execution_id}>
          <Link
            to="/logs/execution/$executionId"
            params={{ executionId: r.execution_id }}
            className="flex items-center gap-3 px-1 py-2 text-sm hover:bg-muted/30"
          >
            <StatusPill identity={executionStatusIdentity(r.status)} />
            <span className="min-w-0 flex-1 truncate font-mono text-xs">{r.execution_id}</span>
            {r.duration_ms != null && (
              <span className="text-xs tabular-nums text-muted-foreground">
                {(r.duration_ms / 1000).toFixed(1)}s
              </span>
            )}
            <span className="w-20 text-right text-xs text-muted-foreground">
              {formatRelative(r.start_time)}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

function WorkflowDetailPage() {
  const { workflowName: name } = Route.useParams();
  const { tab = "graph" } = Route.useSearch();
  const navigate = Route.useNavigate();
  const qc = useQueryClient();
  const allowed = useAllowed();
  const n = encodeURIComponent(name);

  const wf = useQuery({ queryKey: QK.workflow(name), queryFn: () => workflowsApi.get(name) });
  const catalog = useQuery({
    queryKey: QK.builderCatalog(),
    queryFn: workflowsApi.builderCatalog,
    staleTime: 30_000,
  });
  const validation = useQuery({
    queryKey: ["workflow", name, "validation", wf.dataUpdatedAt],
    queryFn: () => workflowsApi.validate(wf.data!),
    enabled: !!wf.data,
  });
  const script = useQuery({
    queryKey: ["workflow", name, "script"],
    queryFn: () => workflowsApi.script(name),
    enabled: tab === "script",
  });

  const [selected, setSelected] = useState<WorkflowStep | null>(null);
  const [deployOpen, setDeployOpen] = useState(false);
  const [classifyOpen, setClassifyOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  usePageCrumbs([{ label: "Workflows", to: "/workflows" }, { label: name }]);

  const issues = useMemo(() => validation.data?.issues ?? [], [validation.data]);
  const graph = useMemo(() => {
    if (!wf.data) return null;
    // Saved positions are ignored on purpose: lay the graph out afresh.
    const { nodes, edges } = stepsToGraph({ ...wf.data, ui_layout: {} }, issues);
    return { nodes: layoutGraph(nodes, edges), edges };
  }, [wf.data, issues]);

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: QK.workflow(name) });
    void qc.invalidateQueries({ queryKey: ["workflows"] });
  };
  const publish = useMutation({
    mutationFn: () => workflowsApi.publish(name),
    onSuccess: () => {
      toast.success(`${name} published — registered on the ${PROVIDER.workflowServer}.`);
      invalidate();
    },
    onError: (e) => toast.error(`Could not publish: ${errorMessage(e)}`),
  });
  const exportWf = useMutation({
    mutationFn: () => workflowsApi.exportWorkflow(name),
    onSuccess: () => toast.success(`${name} exported to the workflow registry.`),
    onError: (e) => toast.error(`Could not export: ${errorMessage(e)}`),
  });

  if (wf.isLoading) {
    return (
      <div className="flex items-center gap-2 p-8 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading {name}…
      </div>
    );
  }
  if (wf.isError && !(isAxiosError(wf.error) && wf.error.response?.status === 404)) {
    return (
      <ErrorState
        title={`Could not load ${name}`}
        error={wf.error}
        onRetry={() => void wf.refetch()}
      />
    );
  }
  const def = wf.data;
  if (!def) {
    return (
      <EmptyState
        icon={<Workflow />}
        title={`No workflow named ${name}`}
        description="It may have been renamed, archived or deleted."
        action={
          <Button asChild variant="outline">
            <Link to="/workflows">Back to workflows</Link>
          </Button>
        }
      />
    );
  }

  const canEdit = allowed("PUT", `/api/workflows/${n}`) && !def.archived;
  const canRun = allowed("POST", `/api/workflows/${n}/execute`) && !def.archived;
  const canPublish = allowed("POST", `/api/workflows/${n}/publish`) && !def.archived;
  const canExport = allowed("POST", `/api/workflows/${n}/export`);
  const canDeploy = allowed("GET", `/api/workflows/${n}/deployment/manifest`);
  const canClassify =
    allowed("PUT", `/api/ontology/annotations/workflow/${n}`) ||
    allowed("POST", "/api/ontology/annotations");
  const errors = issues.filter((i) => i.severity === "error").length;

  return (
    <StepCatalogContext.Provider value={catalog.data ?? null}>
      <div className="space-y-5">
        <PageHeader
          eyebrow="Workflow"
          title={<span className="font-mono">{def.name}</span>}
          description={
            <span className="flex flex-col gap-2">
              {def.description && <span>{def.description}</span>}
              <span className="flex flex-wrap items-center gap-1.5">
                <DeployBadge deployed={def.is_deployed} />
                <SourceBadge source={def.source} name={def.name} />
                <span className="text-xs text-muted-foreground">
                  {def.steps.length} step{def.steps.length === 1 ? "" : "s"}
                  {def.is_deployed
                    ? ` · running on the ${PROVIDER.workflowServer}`
                    : " · not yet on the workflow server"}
                </span>
              </span>
            </span>
          }
          actions={
            <div className="flex flex-wrap gap-2">
              {canRun && (
                <Button asChild>
                  <Link to="/workflows/$workflowName/execute" params={{ workflowName: name }}>
                    <Play /> Run
                  </Link>
                </Button>
              )}
              {canEdit && (
                <Button asChild variant="outline">
                  <Link to="/workflows/$workflowName/edit" params={{ workflowName: name }}>
                    <Pencil /> Edit
                  </Link>
                </Button>
              )}
              {canEdit && (
                <Button asChild variant="outline">
                  <Link to="/workflows/$workflowName/refine" params={{ workflowName: name }}>
                    <Wand2 /> Refine
                  </Link>
                </Button>
              )}
              {canPublish && (
                <Button
                  variant="outline"
                  disabled={publish.isPending || errors > 0}
                  title={errors ? "Fix the validation errors first" : undefined}
                  onClick={() => publish.mutate()}
                >
                  {publish.isPending ? <Loader2 className="animate-spin" /> : <Rocket />}{" "}
                  {def.is_deployed ? "Republish" : "Publish"}
                </Button>
              )}
              {canExport && (
                <Button
                  variant="ghost"
                  disabled={exportWf.isPending}
                  onClick={() => exportWf.mutate()}
                >
                  {exportWf.isPending ? <Loader2 className="animate-spin" /> : <Share2 />} Export to
                  the workflow registry
                </Button>
              )}
              {canDeploy && (
                <Button variant="ghost" onClick={() => setDeployOpen(true)}>
                  <Package /> Deploy package
                </Button>
              )}
              {canClassify && (
                <Button variant="ghost" onClick={() => setClassifyOpen(true)}>
                  <Tags /> Classify
                </Button>
              )}
              <Button variant="ghost" onClick={() => setHistoryOpen(true)}>
                <History /> Metrics
              </Button>
            </div>
          }
        />

        <Tabs
          value={tab}
          onValueChange={(v) =>
            void navigate({ search: v === "graph" ? {} : { tab: v as DetailTab }, replace: true })
          }
        >
          <TabsList>
            <TabsTrigger value="graph">
              <GitBranch className="mr-1 h-3.5 w-3.5" /> Graph
            </TabsTrigger>
            <TabsTrigger value="script">
              <Code2 className="mr-1 h-3.5 w-3.5" /> Script
            </TabsTrigger>
            <TabsTrigger value="rules">
              <ShieldCheck className="mr-1 h-3.5 w-3.5" /> Rules
            </TabsTrigger>
            <TabsTrigger value="runs">
              <ScrollText className="mr-1 h-3.5 w-3.5" /> Runs
            </TabsTrigger>
          </TabsList>

          <TabsContent value="graph" className="mt-4 space-y-4">
            <div className="grid gap-4 xl:grid-cols-[1fr_320px]">
              <div className="space-y-2">
                {graph && graph.nodes.length > 0 ? (
                  <GraphCanvas
                    nodes={graph.nodes}
                    edges={graph.edges}
                    catalog={catalog.data}
                    className="h-[560px] rounded-xl border border-border"
                    minimap
                    fitKey={wf.dataUpdatedAt}
                    onNodeClick={(node) =>
                      setSelected(def.steps.find((s) => s.id === node.id) ?? null)
                    }
                  />
                ) : (
                  <EmptyState
                    icon={<Workflow />}
                    title="No steps yet"
                    description="Open the builder to add the first step."
                  />
                )}
                <GraphLegend />
              </div>
              <Section title="Validation" icon={<ShieldCheck />}>
                {validation.isLoading ? (
                  <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
                ) : validation.isError ? (
                  <p className="text-sm text-red-400">{errorMessage(validation.error)}</p>
                ) : (
                  <>
                    <ValidationSummary result={validation.data} />
                    <IssueList
                      issues={issues}
                      onSelect={(id) => setSelected(def.steps.find((s) => s.id === id) ?? null)}
                    />
                  </>
                )}
              </Section>
            </div>
          </TabsContent>

          <TabsContent value="script" className="mt-4">
            <Section
              title="Generated script"
              icon={<Code2 />}
              actions={
                script.data?.line_count ? (
                  <span className="text-xs text-muted-foreground">
                    {script.data.line_count} lines
                  </span>
                ) : null
              }
            >
              {script.isLoading ? (
                <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
              ) : script.isError ? (
                <ErrorState
                  title="Could not generate the script"
                  error={script.error}
                  onRetry={() => void script.refetch()}
                />
              ) : script.data ? (
                <>
                  {script.data.stale && (
                    <p className="text-xs text-amber-300">
                      The published script is older than this definition — publish again to update
                      the {PROVIDER.worker}.
                    </p>
                  )}
                  <CodeBlock code={script.data.code} language="python" maxHeight={640} />
                </>
              ) : null}
            </Section>
          </TabsContent>

          <TabsContent value="rules" className="mt-4">
            <Section title="Rules that apply" icon={<ShieldCheck />}>
              <WorkflowRulesPanel name={name} />
            </Section>
          </TabsContent>

          <TabsContent value="runs" className="mt-4">
            <Section title="Recent runs" icon={<ScrollText />}>
              <RecentRuns name={name} />
            </Section>
          </TabsContent>
        </Tabs>

        <StepDetailsDialog
          step={selected}
          definition={def}
          issues={selected ? issues.filter((i) => i.step_id === selected.id) : []}
          onOpenChange={(o) => !o && setSelected(null)}
        />
        {canDeploy && (
          <DeployPackageModal workflowName={name} open={deployOpen} onOpenChange={setDeployOpen} />
        )}
        <WorkflowClassificationModal
          workflowName={name}
          open={classifyOpen}
          onOpenChange={setClassifyOpen}
        />
        <WorkflowHistoryPanel name={name} open={historyOpen} onOpenChange={setHistoryOpen} />
      </div>
    </StepCatalogContext.Provider>
  );
}
