/**
 * `/libraries/$id`: one document library — its documents and uploads, edit and delete. There is no
 * single-library GET, so the library is picked out of the list.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ChevronLeft, Library as LibraryIcon, Pencil, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { librariesApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import { LibraryFormDialog } from "@/components/libraries/LibraryFormDialog";
import { DocumentsPanel } from "@/components/libraries/LibraryPanels";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";
import { useAllowed } from "@/lib/policy";

export const Route = createFileRoute("/libraries/$id")({
  head: () => ({ meta: [{ title: "Library — Agentic AI Design Patterns" }] }),
  component: LibraryDetailPage,
});

function LibraryDetailPage() {
  const { id } = Route.useParams();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const allowed = useAllowed();
  const q = useQuery({ queryKey: QK.libraries(), queryFn: librariesApi.list });
  const library = q.data?.find((l) => l.id === id);
  const [editOpen, setEditOpen] = useState(false);
  usePageCrumbs(
    library ? [{ label: "Libraries", to: "/libraries" }, { label: library.name }] : null,
  );
  const remove = useMutation({
    mutationFn: () => librariesApi.remove(id),
    onSuccess: async () => {
      toast.success("Library deleted.");
      await qc.invalidateQueries({ queryKey: QK.libraries() });
      void navigate({ to: "/libraries" });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (q.isLoading) return <Skeleton className="h-96" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (!library)
    return (
      <EmptyState
        icon={<LibraryIcon />}
        title="Library not found"
        description="It may have been deleted."
        action={
          <Button asChild variant="outline">
            <Link to="/libraries">Back to libraries</Link>
          </Button>
        }
      />
    );

  return (
    <div className="space-y-5">
      <Link
        to="/libraries"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> Libraries
      </Link>
      <PageHeader
        title={library.name}
        description={
          <span className="flex flex-wrap items-center gap-x-3">
            {library.description || "No description"} <CreatedAt value={library.created_at} />
          </span>
        }
        actions={
          <div className="flex gap-2">
            {allowed("PUT", `/api/libraries/${id}`) && (
              <Button variant="outline" onClick={() => setEditOpen(true)}>
                <Pencil /> Edit
              </Button>
            )}
            {allowed("DELETE", `/api/libraries/${id}`) && (
              <Button
                variant="outline"
                className="text-red-400"
                disabled={remove.isPending}
                onClick={() => {
                  if (window.confirm(`Delete the library “${library.name}” and its documents?`))
                    remove.mutate();
                }}
              >
                <Trash2 /> Delete
              </Button>
            )}
          </div>
        }
      />
      <DocumentsPanel libraryId={id} />
      <LibraryFormDialog open={editOpen} onOpenChange={setEditOpen} library={library} />
    </div>
  );
}
