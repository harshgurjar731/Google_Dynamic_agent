/**
 * The UI for bulk selection on list pages. State and deletion live in `lib/bulkSelection`.
 * The bar is the same height either way, so the grid never jumps.
 */
import { useState, type ReactNode } from "react";
import { Check, Loader2, Minus, Trash2, X } from "lucide-react";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { plural, type BulkSelection } from "@/lib/bulkSelection";
import { cn } from "@/lib/utils";

export function TriStateBox({
  checked,
  indeterminate = false,
  onChange,
  label,
  className,
}: {
  checked: boolean;
  indeterminate?: boolean;
  onChange: () => void;
  label: string;
  className?: string | undefined;
}) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={indeterminate ? "mixed" : checked}
      aria-label={label}
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        onChange();
      }}
      className={cn(
        "inline-flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors",
        checked || indeterminate
          ? "border-primary bg-primary text-primary-foreground"
          : "border-border-strong bg-background hover:border-primary/60",
        className,
      )}
    >
      {indeterminate ? (
        <Minus className="h-3 w-3" />
      ) : checked ? (
        <Check className="h-3 w-3" />
      ) : null}
    </button>
  );
}

export function BulkActionBar<T>({
  selection,
  noun,
  onDelete,
  deleting,
  extra,
}: {
  selection: BulkSelection<T>;
  noun: string;
  onDelete: () => void | Promise<void>;
  deleting: boolean;
  extra?: ReactNode;
}) {
  const [confirm, setConfirm] = useState(false);
  if (!selection.enabled || !selection.selectable.length) return null;
  const n = selection.count;
  return (
    <div className="sticky top-14 z-10 flex h-10 items-center">
      <div
        className={cn(
          "flex h-9 items-center gap-2 rounded-full px-3 text-xs transition-colors",
          n
            ? "border border-primary/40 bg-background/90 shadow-lg backdrop-blur"
            : "text-muted-foreground",
        )}
      >
        <TriStateBox
          checked={selection.allSelected}
          indeterminate={selection.someSelected && !selection.allSelected}
          onChange={selection.toggleAll}
          label={selection.allSelected ? "Clear selection" : `Select all ${plural(noun, 2)}`}
        />
        <span>{n ? `${n} ${plural(noun, n)} selected` : `Select ${plural(noun, 2)}`}</span>
        {n > 0 && (
          <>
            {extra}
            <Button
              size="xs"
              variant="destructive"
              onClick={() => setConfirm(true)}
              disabled={deleting}
            >
              {deleting ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
            </Button>
            <Button
              size="icon-xs"
              variant="ghost"
              onClick={selection.clear}
              aria-label="Clear selection"
            >
              <X />
            </Button>
          </>
        )}
      </div>
      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              Delete {n} {plural(noun, n)}?
            </AlertDialogTitle>
            <AlertDialogDescription>This can't be undone.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={() => {
                setConfirm(false);
                void onDelete();
              }}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

export function SelectableItem<T>({
  selection,
  id,
  item,
  children,
  className,
}: {
  selection: BulkSelection<T>;
  id: string;
  item: T;
  children: ReactNode;
  className?: string | undefined;
}) {
  const can = selection.enabled && selection.canSelect(item);
  const on = selection.isSelected(id);
  return (
    <div
      className={cn("group/select relative", on && "rounded-xl ring-2 ring-primary/60", className)}
    >
      {children}
      {can && (
        // A corner badge outside the card's content, so it never covers the card's own actions.
        // Shown on hover or focus, while anything is selected, and always on touch screens.
        <div
          className={cn(
            "absolute -top-2 -left-2 z-[2] flex rounded-md border border-border bg-background p-1 shadow-sm transition-opacity",
            on || selection.count > 0
              ? "opacity-100"
              : "opacity-0 group-hover/select:opacity-100 focus-within:opacity-100 [@media(hover:none)]:opacity-100",
          )}
        >
          <TriStateBox
            checked={on}
            onChange={() => selection.toggle(id)}
            label={on ? "Deselect" : "Select"}
          />
        </div>
      )}
    </div>
  );
}

export function RowCheckbox<T>({
  selection,
  id,
  item,
}: {
  selection: BulkSelection<T>;
  id: string;
  item: T;
}) {
  if (!selection.enabled || !selection.canSelect(item))
    return <span className="inline-block h-4 w-4" />;
  const on = selection.isSelected(id);
  return (
    <TriStateBox
      checked={on}
      onChange={() => selection.toggle(id)}
      label={on ? "Deselect" : "Select"}
    />
  );
}
