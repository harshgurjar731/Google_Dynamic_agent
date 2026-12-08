/** `/knowledge`: build guidance, the sources it was distilled from, retrieval testing and feedback. */
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ArrowRight } from "lucide-react";

import { knowledgeApi } from "@/api/knowledge";
import { GuidancePanel } from "@/components/knowledge/GuidancePanel";
import { FeedbackPanel, TryRetrievalPanel } from "@/components/knowledge/RetrievalPanels";
import { SourcesPanel } from "@/components/knowledge/SourcesPanel";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

export const Route = createFileRoute("/knowledge")({
  head: () => ({ meta: [{ title: "Knowledge — Agentic AI Design Patterns" }] }),
  component: KnowledgePage,
});

function total(counts: Record<string, number> | undefined): number {
  return Object.values(counts ?? {}).reduce((a, b) => a + b, 0);
}

function Badge({ n }: { n: number }) {
  return n ? (
    <span className="ml-1.5 rounded-full bg-muted px-1.5 text-[10px] tabular-nums">{n}</span>
  ) : null;
}

function KnowledgePage() {
  const counts = useQuery({
    queryKey: ["knowledge", "counts"],
    queryFn: knowledgeApi.counts,
    staleTime: 30_000,
  });
  const c = counts.data?.counts ?? {};
  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Knowledge"
        title="Build guidance"
        description="What the platform has learned about building agents and workflows, where it came from, and how well it is retrieved."
        actions={
          <Button asChild variant="outline" size="sm">
            <Link to="/industry-knowledge">
              Industry knowledge <ArrowRight />
            </Link>
          </Button>
        }
      />
      <Tabs defaultValue="guidance">
        <TabsList>
          <TabsTrigger value="guidance">
            Guidance <Badge n={total(c["guidance"])} />
          </TabsTrigger>
          <TabsTrigger value="sources">
            Sources <Badge n={Number(counts.data?.["sources"] ?? 0)} />
          </TabsTrigger>
          <TabsTrigger value="retrieval">Try retrieval</TabsTrigger>
          <TabsTrigger value="feedback">Feedback</TabsTrigger>
        </TabsList>
        <TabsContent value="guidance" className="mt-4">
          <GuidancePanel />
        </TabsContent>
        <TabsContent value="sources" className="mt-4">
          <SourcesPanel />
        </TabsContent>
        <TabsContent value="retrieval" className="mt-4">
          <TryRetrievalPanel />
        </TabsContent>
        <TabsContent value="feedback" className="mt-4">
          <FeedbackPanel />
        </TabsContent>
      </Tabs>
    </div>
  );
}
