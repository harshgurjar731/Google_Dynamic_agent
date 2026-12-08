/** Lists every rule category, built-in and custom, in the same way, with edit and delete. */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Eye, Lock, Pencil, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { rulesApi } from "@/api/rules";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { RuleCategory } from "@/types";

import { CategoryEditorDialog } from "./CategoryEditorDialog";
import { CategoryBadge } from "./RuleScopingControls";
import { useRuleCategories } from "./ruleScoping";

function CategoryRow({
  category,
  onEdit,
  onDelete,
}: {
  category: RuleCategory;
  onEdit: () => void;
  onDelete: () => void;
}) {
  return (
    <div className="flex items-center gap-2 rounded-md border border-border px-3 py-2">
      <CategoryBadge category={category} />
      <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground">
        {category.description}
      </span>
      <span className="text-xs text-muted-foreground tabular-nums">{category.rules} rules</span>
      {category.builtin && (
        <Lock className="h-3.5 w-3.5 text-muted-foreground" aria-label="Built in" />
      )}
      <Button
        size="icon"
        variant="ghost"
        className="h-7 w-7"
        aria-label={category.builtin ? "View" : "Edit"}
        onClick={onEdit}
      >
        {category.builtin ? <Eye /> : <Pencil />}
      </Button>
      {!category.builtin && (
        <Button
          size="icon"
          variant="ghost"
          className="h-7 w-7"
          aria-label="Delete"
          onClick={onDelete}
        >
          <Trash2 />
        </Button>
      )}
    </div>
  );
}

export function ManageCategoriesDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const qc = useQueryClient();
  const cats = useRuleCategories();
  const [editing, setEditing] = useState<{ category: RuleCategory | null } | null>(null);
  const remove = useMutation({
    mutationFn: (c: RuleCategory) => rulesApi.removeCategory(c.id),
    onSuccess: () => {
      toast.success("Category deleted.");
      void qc.invalidateQueries({ queryKey: ["rules"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>Rule categories</DialogTitle>
        </DialogHeader>
        <div className="max-h-[60vh] space-y-1.5 overflow-auto">
          {(cats.data ?? []).map((c) => (
            <CategoryRow
              key={c.id}
              category={c}
              onEdit={() => setEditing({ category: c })}
              onDelete={() => {
                if (
                  window.confirm(`Delete the category "${c.name}"? Its rules stay, uncategorised.`)
                )
                  remove.mutate(c);
              }}
            />
          ))}
        </div>
        <Button variant="outline" onClick={() => setEditing({ category: null })}>
          <Plus /> New category
        </Button>
        <CategoryEditorDialog
          open={!!editing}
          onOpenChange={(o) => !o && setEditing(null)}
          category={editing?.category ?? null}
        />
      </DialogContent>
    </Dialog>
  );
}
