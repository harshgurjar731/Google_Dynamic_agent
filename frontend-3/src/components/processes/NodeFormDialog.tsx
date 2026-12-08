/**
 * Creates or edits a node of the process tree: an industry, domain or subdomain (domain concepts) or
 * a process or subprocess (process concepts). Synonyms are what goal matching scores a request
 * against.
 */
import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { processesApi, type ProcessConcept } from "@/api/processes";
import { QK } from "@/api/queryKeys";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

export function NodeFormDialog({
  open,
  onOpenChange,
  node,
  create,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  node?: ProcessConcept | null | undefined;
  create?: { level: string; parentId: string | null } | null | undefined;
  onSaved?: ((c: ProcessConcept | null) => void) | undefined;
}) {
  const qc = useQueryClient();
  const [label, setLabel] = useState("");
  const [definition, setDefinition] = useState("");
  const [synonyms, setSynonyms] = useState("");
  useEffect(() => {
    if (!open) return;
    setLabel(node?.label ?? "");
    setDefinition(node?.definition ?? "");
    setSynonyms((node?.synonyms ?? []).join(", "));
  }, [open, node]);
  const syns = synonyms
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["processes"] });
    void qc.invalidateQueries({ queryKey: QK.ontology() });
  };
  const save = useMutation({
    mutationFn: () =>
      node
        ? processesApi.updateNode(node.id, { label: label.trim(), definition, synonyms: syns })
        : processesApi.createNode({
            level: create!.level,
            label: label.trim(),
            parent_id: create!.parentId,
            definition,
            synonyms: syns,
          }),
    onSuccess: (c) => {
      toast.success(node ? "Saved." : `Added “${c.label}”.`);
      refresh();
      onSaved?.(c);
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => processesApi.deleteNode(node!.id, true),
    onSuccess: () => {
      toast.success(`Deleted “${node?.label}”.`);
      refresh();
      onSaved?.(null);
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const level = node?.level_name ?? create?.level ?? "node";
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{node ? `Edit ${level}` : `New ${level}`}</DialogTitle>
          <DialogDescription>
            Synonyms are what goal matching scores a request against.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>Name</Label>
            <Input value={label} onChange={(e) => setLabel(e.target.value)} autoFocus />
          </div>
          <div className="space-y-1.5">
            <Label>Definition</Label>
            <Textarea value={definition} onChange={(e) => setDefinition(e.target.value)} rows={3} />
          </div>
          <div className="space-y-1.5">
            <Label>Synonyms (comma-separated)</Label>
            <Input
              value={synonyms}
              onChange={(e) => setSynonyms(e.target.value)}
              placeholder="invoice approval, AP approval, bill sign-off"
            />
          </div>
        </div>
        <DialogFooter>
          {node && (
            <Button
              variant="ghost"
              className="mr-auto text-red-300"
              disabled={remove.isPending}
              onClick={() => {
                if (window.confirm(`Delete “${node.label}” and everything under it?`))
                  remove.mutate();
              }}
            >
              <Trash2 /> Delete
            </Button>
          )}
          <Button onClick={() => save.mutate()} disabled={!label.trim() || save.isPending}>
            {save.isPending && <Loader2 className="animate-spin" />} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
