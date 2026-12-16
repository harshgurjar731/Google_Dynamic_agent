/** Registers an MCP server. The Tool Service handshakes with it and discovers its tools. */
import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { mcpApi } from "@/api";
import { errorMessage } from "@/api/client";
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

export interface McpServerDraft {
  name: string;
  url: string;
  description?: string | undefined;
}

export function RegisterMcpDialog({
  open,
  onOpenChange,
  initial,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  /** Pre-fills the form, e.g. from a connector that points at the same server. */
  initial?: McpServerDraft | null | undefined;
}) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [description, setDescription] = useState("");
  useEffect(() => {
    if (open) {
      setName(initial?.name ?? "");
      setUrl(initial?.url ?? "");
      setDescription(initial?.description ?? "");
    }
  }, [open, initial]);
  const add = useMutation({
    mutationFn: () =>
      mcpApi.addServer({ name: name.trim(), url: url.trim(), description: description.trim() }),
    onSuccess: () => {
      toast.success(`Registered ${name.trim()}`);
      void qc.invalidateQueries({ queryKey: ["mcp"] });
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const ok = /^[A-Za-z0-9_-]{1,64}$/.test(name.trim()) && /^https?:\/\//.test(url.trim());
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>Register an MCP server</DialogTitle>
          <DialogDescription>
            The tool service connects to it (Streamable HTTP) and lists its tools.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>Name</Label>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="font-mono"
              placeholder="github"
            />
          </div>
          <div className="space-y-1.5">
            <Label>URL</Label>
            <Input
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://mcp.example.com/mcp"
            />
          </div>
          <div className="space-y-1.5">
            <Label>Description</Label>
            <Input value={description} onChange={(e) => setDescription(e.target.value)} />
          </div>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={() => add.mutate()} disabled={!ok || add.isPending}>
            {add.isPending && <Loader2 className="animate-spin" />} Register
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
