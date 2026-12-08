/** `/libraries`: the document libraries, with search, sort, create and bulk delete. */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Library as LibraryIcon, Plus, Search } from "lucide-react";
import { toast } from "sonner";

import { librariesApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { LibraryCard } from "@/components/libraries/LibraryCard";
import { LibraryFormDialog } from "@/components/libraries/LibraryFormDialog";
import { BulkActionBar, SelectableItem } from "@/components/shared/BulkSelection";
import { PageHeader } from "@/components/shared/PageHeader";
import { SortSelect } from "@/components/shared/SortSelect";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useBulkDelete, useBulkSelection } from "@/lib/bulkSelection";
import { useAllowed } from "@/lib/policy";
import { applySort, standardSorts, useSortKey } from "@/lib/sorting";
import type { Library } from "@/types";

export const Route = createFileRoute("/libraries/")({
  head: () => ({ meta: [{ title: "Libraries — Agentic AI Design Patterns" }] }),
  component: LibrariesIndexPage,
});

const SORTS = standardSorts<Library>(
  (l) => l.name,
  (l) => l.created_at,
);
const getId = (l: Library) => l.id;
const getLabel = (l: Library) => l.name;
const always = () => true;

function LibrariesIndexPage() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const allowed = useAllowed();
  const q = useQuery({ queryKey: QK.libraries(), queryFn: librariesApi.list });
  const [sort, setSort] = useSortKey("libraries");
  const [text, setText] = useState("");
  const [editing, setEditing] = useState<Library | null | "new">(null);
  const all = useMemo(() => q.data ?? [], [q.data]);
  const list = useMemo(() => {
    const t = text.trim().toLowerCase();
    const found = t
      ? all.filter(
          (l) =>
            l.name.toLowerCase().includes(t) || (l.description ?? "").toLowerCase().includes(t),
        )
      : all;
    return applySort(found, SORTS, sort);
  }, [all, text, sort]);
  const canCreate = allowed("POST", "/api/libraries");
  const canDelete = allowed("DELETE", "/api/libraries/x");
  const selection = useBulkSelection(list, getId, always, getLabel, canDelete);
  const bulk = useBulkDelete({
    noun: "library",
    deleteOne: librariesApi.remove,
    invalidate: [QK.libraries()],
    selection,
  });
  const remove = useMutation({
    mutationFn: (l: Library) => librariesApi.remove(l.id),
    onSuccess: async () => {
      toast.success("Library deleted.");
      await qc.invalidateQueries({ queryKey: QK.libraries() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Knowledge"
        title="Libraries"
        description="Document collections agents search and cite. Upload files once and attach the library to any agent."
        actions={
          canCreate && (
            <Button onClick={() => setEditing("new")}>
              <Plus /> New library
            </Button>
          )
        }
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Search libraries"
              className="h-8 w-60 pl-8"
            />
          </div>
          <BulkActionBar
            selection={selection}
            noun="library"
            onDelete={bulk.run}
            deleting={bulk.running}
          />
        </div>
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
        all.length ? (
          <EmptyState
            icon={<Search />}
            title="No libraries match that search"
            description="Try another word, or clear the search."
          />
        ) : (
          <EmptyState
            icon={<LibraryIcon />}
            title="No libraries yet"
            description="Create a library, then upload the documents agents should know."
          />
        )
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {list.map((l) => (
            <SelectableItem key={l.id} selection={selection} id={l.id} item={l}>
              <LibraryCard
                library={l}
                onEdit={setEditing}
                onDelete={(x) => {
                  if (window.confirm(`Delete the library “${x.name}” and its documents?`))
                    remove.mutate(x);
                }}
              />
            </SelectableItem>
          ))}
        </div>
      )}
      <LibraryFormDialog
        open={editing !== null}
        onOpenChange={(o) => !o && setEditing(null)}
        library={editing === "new" ? null : editing}
        onSaved={(l) => {
          if (editing === "new") void navigate({ to: "/libraries/$id", params: { id: l.id } });
        }}
      />
    </div>
  );
}
