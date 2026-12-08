/** Creates a library, or edits one when `library` is given. */
import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { librariesApi } from "@/api";
import { errorMessage } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import type { Library } from "@/types";

export function LibraryFormDialog({
  open,
  onOpenChange,
  library,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  library?: Library | null | undefined;
  onSaved?: ((l: Library) => void) | undefined;
}) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  useEffect(() => {
    if (open) {
      setName(library?.name ?? "");
      setDescription(library?.description ?? "");
    }
  }, [open, library]);
  const save = useMutation({
    mutationFn: () => {
      const body = { name: name.trim(), description: description.trim() };
      return library ? librariesApi.update(library.id, body) : librariesApi.create(body);
    },
    onSuccess: (l) => {
      toast.success(library ? "Library updated." : "Library created.");
      void qc.invalidateQueries({ queryKey: ["libraries"] });
      if (library) void qc.invalidateQueries({ queryKey: ["library", library.id] });
      onSaved?.(l);
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{library ? "Edit library" : "New library"}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>Name</Label>
            <Input value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          </div>
          <div className="space-y-1.5">
            <Label>Description</Label>
            <Textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={3}
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} disabled={!name.trim() || save.isPending}>
            {save.isPending && <Loader2 className="animate-spin" />} {library ? "Save" : "Create"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
