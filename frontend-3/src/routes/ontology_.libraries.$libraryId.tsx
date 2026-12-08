/**
 * `/ontology/libraries/$libraryId`: one library's knowledge-graph workspace (documents, extraction,
 * its ontology and domains). `ontology_` is non-nested, so it does not render inside the Catalog hub.
 */
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Database } from "lucide-react";

import { ragApi } from "@/api";
import { QK } from "@/api/queryKeys";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import { LibraryWorkspace } from "@/components/ontology/LibraryDetail";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";

export const Route = createFileRoute("/ontology_/libraries/$libraryId")({
  head: () => ({ meta: [{ title: "Library — Ontology — Agentic AI Design Patterns" }] }),
  component: OntologyLibraryPage,
});

function OntologyLibraryPage() {
  const { libraryId } = Route.useParams();
  // Usually already cached from the card grid on the Libraries and graph view.
  const q = useQuery({ queryKey: QK.ragOverview(), queryFn: ragApi.overview });
  const lib = q.data?.libraries.find((l) => l.id === libraryId);
  usePageCrumbs(lib ? [{ label: "Catalog", to: "/ontology" }, { label: lib.name }] : null);

  if (q.isLoading) return <Skeleton className="h-96" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (!lib)
    return (
      <EmptyState
        icon={<Database />}
        title="Library not found"
        description="It may have been deleted, or it belongs to another workspace."
        action={
          <Button asChild variant="outline">
            <Link to="/ontology" search={{ tab: "rag" }}>
              Back to libraries
            </Link>
          </Button>
        }
      />
    );
  return <LibraryWorkspace libraryId={libraryId} />;
}
