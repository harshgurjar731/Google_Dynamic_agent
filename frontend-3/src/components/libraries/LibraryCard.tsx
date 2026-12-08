/** One library on the Libraries page. Clicking anywhere opens its documents. */
import { Link } from "@tanstack/react-router";
import { FileText, Library as LibraryIcon, Pencil, Trash2 } from "lucide-react";
import type { ReactNode } from "react";

import { CreatedAt } from "@/components/shared/CreatedAt";
import { useAllowed } from "@/lib/policy";
import type { Library } from "@/types";

export function LibraryCard({
  library,
  onEdit,
  onDelete,
  select,
}: {
  library: Library;
  onEdit?: ((l: Library) => void) | undefined;
  onDelete?: ((l: Library) => void) | undefined;
  select?: ReactNode;
}) {
  const allowed = useAllowed();
  const canEdit = allowed("PUT", `/api/libraries/${library.id}`);
  const canDelete = allowed("DELETE", `/api/libraries/${library.id}`);
  const stop = (fn: () => void) => (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    fn();
  };
  return (
    <Link
      to="/libraries/$id"
      params={{ id: library.id }}
      className="group relative flex flex-col gap-3 rounded-xl border border-border bg-card/60 p-4 transition-colors hover:border-primary/50"
    >
      <div className="flex items-start gap-2.5">
        {select}
        <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary/15 text-primary">
          <LibraryIcon className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium">{library.name}</p>
          <p className="line-clamp-2 text-xs text-muted-foreground">
            {library.description || "No description"}
          </p>
        </div>
      </div>
      <div className="mt-auto flex items-center justify-between text-xs text-muted-foreground">
        <span className="flex items-center gap-1">
          <FileText className="h-3.5 w-3.5" /> {library.nb_documents ?? 0} document
          {library.nb_documents === 1 ? "" : "s"}
        </span>
        <CreatedAt value={library.created_at} />
      </div>
      {(canEdit || canDelete) && (onEdit || onDelete) && (
        <div className="absolute top-3 right-3 hidden gap-1 group-hover:flex">
          {canEdit && onEdit && (
            <button
              type="button"
              aria-label="Edit"
              className="rounded p-1 hover:bg-accent"
              onClick={stop(() => onEdit(library))}
            >
              <Pencil className="h-3.5 w-3.5" />
            </button>
          )}
          {canDelete && onDelete && (
            <button
              type="button"
              aria-label="Delete"
              className="rounded p-1 hover:bg-accent hover:text-red-300"
              onClick={stop(() => onDelete(library))}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      )}
    </Link>
  );
}
