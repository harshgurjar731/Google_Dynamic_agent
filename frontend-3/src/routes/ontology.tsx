/**
 * `/ontology`: the Catalog hub. With no view chosen it shows one card per view; choosing one keeps it
 * in `?tab=`, so a refresh or a shared link lands in the same place. Industry knowledge has its own
 * page, linked from the header.
 */
import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import {
  ArrowLeft,
  ArrowRight,
  BookOpenCheck,
  Compass,
  Database,
  Network,
  Search,
  SearchCheck,
  Tags,
  Telescope,
  type LucideIcon,
} from "lucide-react";

import { ontologyApi } from "@/api";
import { AnnotationsTab } from "@/components/ontology/AnnotationsTab";
import { TONE_VAR, type GraphTone } from "@/components/ontology/graphTones";
import { OverviewTab } from "@/components/ontology/OverviewTab";
import { QueryTab } from "@/components/ontology/QueryTab";
import { RagTab } from "@/components/ontology/RagTab";
import { RetrievalTab } from "@/components/ontology/RetrievalTab";
import { ScopeTab } from "@/components/ontology/ScopeTab";
import { VocabularyTab } from "@/components/ontology/VocabularyTab";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/ErrorState";
import { cn } from "@/lib/utils";

const VIEWS = [
  "overview",
  "vocabulary",
  "annotations",
  "scope",
  "query",
  "rag",
  "retrieval",
] as const;
type View = (typeof VIEWS)[number];

export const Route = createFileRoute("/ontology")({
  head: () => ({ meta: [{ title: "Catalog — Agentic AI Design Patterns" }] }),
  validateSearch: (s: Record<string, unknown>): { tab?: View | undefined } => ({
    tab: VIEWS.includes(s["tab"] as View) ? (s["tab"] as View) : undefined,
  }),
  component: OntologyPage,
});

interface Feature {
  id: View;
  title: string;
  blurb: string;
  icon: LucideIcon;
  tone: GraphTone;
  /** The overview count shown on the card, if any. */
  count?: string;
  render: () => ReactNode;
}

const FEATURES: Feature[] = [
  {
    id: "overview",
    title: "Graph",
    blurb:
      "Everything on the platform and how it connects — domains, processes, agents, tools, workflows and libraries.",
    icon: Network,
    tone: "primary",
    render: () => <OverviewTab />,
  },
  {
    id: "vocabulary",
    title: "Vocabulary",
    blurb: "The concept schemes, concepts and relations everything else is classified with.",
    icon: BookOpenCheck,
    tone: "domain",
    count: "concepts",
    render: () => <VocabularyTab />,
  },
  {
    id: "annotations",
    title: "Annotations",
    blurb: "Which agents, tools, workflows and libraries are classified under which concepts.",
    icon: Tags,
    tone: "agent",
    count: "annotations",
    render: () => <AnnotationsTab />,
  },
  {
    id: "scope",
    title: "Scope",
    blurb: "Match a goal to the domains and processes it belongs to, the way planning does.",
    icon: Compass,
    tone: "process",
    render: () => <ScopeTab />,
  },
  {
    id: "query",
    title: "Query",
    blurb: "Ask the catalog structured questions: what is classified where, and by whom.",
    icon: Search,
    tone: "workflow",
    render: () => <QueryTab />,
  },
  {
    id: "rag",
    title: "Libraries and graph",
    blurb:
      "Document libraries, the entities and relations extracted from them, and their ingest timelines.",
    icon: Database,
    tone: "library",
    render: () => <RagTab />,
  },
  {
    id: "retrieval",
    title: "Retrieval",
    blurb: "Try a question against the libraries and see what would be retrieved, and why.",
    icon: SearchCheck,
    tone: "knowledge",
    render: () => <RetrievalTab />,
  },
];

function FeatureCard({
  f,
  count,
  onOpen,
}: {
  f: Feature;
  count: number | undefined;
  onOpen: () => void;
}) {
  const Icon = f.icon;
  return (
    <button
      type="button"
      onClick={onOpen}
      className="group flex flex-col gap-2 rounded-xl border border-border bg-card/60 p-4 text-left transition-colors hover:border-primary/50"
    >
      <span className="flex items-center gap-2">
        <span
          className="flex h-8 w-8 items-center justify-center rounded-lg"
          style={{
            background: `color-mix(in oklch, ${TONE_VAR[f.tone]} 18%, transparent)`,
            color: TONE_VAR[f.tone],
          }}
        >
          <Icon className="h-4 w-4" />
        </span>
        <span className="font-medium">{f.title}</span>
        {count !== undefined && (
          <span className="ml-auto text-xs tabular-nums text-muted-foreground">{count}</span>
        )}
      </span>
      <span className="text-xs text-muted-foreground">{f.blurb}</span>
      <span className="mt-auto inline-flex items-center gap-1 text-xs text-primary opacity-0 transition-opacity group-hover:opacity-100">
        Open <ArrowRight className="h-3 w-3" />
      </span>
    </button>
  );
}

/** The card grid. Rows always fill the width; three across only when a row has three. */
function OntologyHub({
  counts,
  onOpen,
}: {
  counts: Record<string, number>;
  onOpen: (v: View) => void;
}) {
  const [graph, ...rest] = FEATURES;
  const rows: Feature[][] = [];
  for (let i = 0; i < rest.length; i += 3) rows.push(rest.slice(i, i + 3));
  // 6 cards split 3 + 3; any remainder of 1 or 2 stretches across the row.
  return (
    <div className="space-y-3">
      {/* The graph spans the whole platform, not just the vocabulary, so it stands alone. */}
      {graph && <FeatureCard f={graph} count={undefined} onOpen={() => onOpen(graph.id)} />}
      {rows.map((row, i) => (
        <div
          key={i}
          className={cn(
            "grid gap-3",
            row.length === 3
              ? "md:grid-cols-3"
              : row.length === 2
                ? "md:grid-cols-2"
                : "grid-cols-1",
          )}
        >
          {row.map((f) => (
            <FeatureCard
              key={f.id}
              f={f}
              count={f.count ? counts[f.count] : undefined}
              onOpen={() => onOpen(f.id)}
            />
          ))}
        </div>
      ))}
    </div>
  );
}

function FeatureBanner({ f, onBack }: { f: Feature; onBack: () => void }) {
  const Icon = f.icon;
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-muted/20 px-3 py-2">
      <Button variant="ghost" size="sm" onClick={onBack}>
        <ArrowLeft /> Catalog
      </Button>
      <Icon className="h-4 w-4" style={{ color: TONE_VAR[f.tone] }} />
      <span className="font-medium">{f.title}</span>
      <span className="hidden text-xs text-muted-foreground md:inline">{f.blurb}</span>
      <span className="ml-auto flex flex-wrap gap-1">
        {FEATURES.filter((o) => o.id !== f.id).map((o) => (
          <Link
            key={o.id}
            to="/ontology"
            search={{ tab: o.id }}
            className="rounded px-2 py-0.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            {o.title}
          </Link>
        ))}
      </span>
    </div>
  );
}

function ActiveView({ f }: { f: Feature }) {
  return <div key={f.id}>{f.render()}</div>;
}

function OntologyPage() {
  const { tab } = Route.useSearch();
  const navigate = useNavigate({ from: "/ontology" });
  const overview = useQuery({
    queryKey: ["ontology", "overview"],
    queryFn: ontologyApi.overview,
    staleTime: 30_000,
  });
  const active = FEATURES.find((f) => f.id === tab);
  const open = (v: View | undefined) => void navigate({ search: { tab: v } });

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Knowledge"
        title="Catalog"
        description="The shared vocabulary the platform classifies everything with, the documents it has read, and the graph that connects them."
        actions={
          <Button asChild variant="outline" size="sm">
            <Link to="/industry-knowledge">
              <Telescope /> Industry knowledge
            </Link>
          </Button>
        }
      />
      {overview.error && !active ? (
        <ErrorState error={overview.error} onRetry={() => void overview.refetch()} />
      ) : active ? (
        <>
          <FeatureBanner f={active} onBack={() => open(undefined)} />
          <ActiveView f={active} />
        </>
      ) : (
        <OntologyHub counts={overview.data?.counts ?? {}} onOpen={open} />
      )}
    </div>
  );
}
