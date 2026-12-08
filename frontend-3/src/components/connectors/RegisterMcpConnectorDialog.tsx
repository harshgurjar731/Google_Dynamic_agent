/**
 * Registers an MCP server as a custom connector, opened from a build's prerequisites question
 * when the integration it needs has no connector yet. As a connector, agents and steps use it
 * like any other and an exported workflow can recreate it (a Tool Service MCP server cannot be
 * exported). An OAuth connector is not usable until someone signs in from the Connectors page.
 */
import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { connectorsApi, type ConnectorInput } from "@/api";
import { errorMessage } from "@/api/client";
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
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import type { Connector } from "@/types";

type Auth = "none" | "bearer" | "oauth";

export function slug(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 64);
}

export function RegisterMcpConnectorDialog({
  open,
  onOpenChange,
  service,
  operations,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  service?: string | undefined;
  operations?: string[] | undefined;
  onSaved?: ((connector: Connector) => void) | undefined;
}) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [server, setServer] = useState("");
  const [auth, setAuth] = useState<Auth>("none");
  const [token, setToken] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");

  useEffect(() => {
    if (!open) return;
    const svc = service || "service";
    setName(slug(`${svc}_mcp`));
    setDescription(
      `${svc} through its MCP server${operations?.length ? ` — ${operations.join(", ")}` : ""}.`,
    );
    setServer("");
    setAuth("none");
    setToken("");
    setClientId("");
    setClientSecret("");
  }, [open, service, operations]);

  const ok =
    /^[A-Za-z0-9_-]{1,64}$/.test(name) &&
    description.trim().length > 0 &&
    /^https?:\/\//.test(server.trim()) &&
    (auth !== "oauth" || (clientId.trim() && clientSecret.trim())) &&
    (auth !== "bearer" || token.trim());

  const save = useMutation({
    mutationFn: async () => {
      const body: ConnectorInput = { name, description: description.trim(), server: server.trim() };
      if (auth === "oauth")
        body.auth_data = { client_id: clientId.trim(), client_secret: clientSecret.trim() };
      const connector = await connectorsApi.create(body);
      if (auth === "bearer")
        await connectorsApi.saveCredentials(connector.id, {
          name: "default",
          credentials: { bearer_token: token.trim() },
          is_default: true,
        });
      return connector;
    },
    onSuccess: (connector) => {
      setToken("");
      setClientSecret("");
      toast.success(
        auth === "oauth"
          ? `Connector "${connector.name}" registered — sign in to it from the Connectors page before the build runs it.`
          : `Connector "${connector.name}" registered.`,
      );
      void qc.invalidateQueries({ queryKey: QK.connectors() });
      onSaved?.(connector);
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>Register an MCP server</DialogTitle>
          <DialogDescription>
            It becomes a connector, so agents and workflow steps use it like any other. The server
            must be reachable from the platform (a public HTTPS URL).
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>Name</Label>
            <Input value={name} onChange={(e) => setName(e.target.value)} className="font-mono" />
          </div>
          <div className="space-y-1.5">
            <Label>Description</Label>
            <Input value={description} onChange={(e) => setDescription(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label>Server URL</Label>
            <Input
              value={server}
              onChange={(e) => setServer(e.target.value)}
              placeholder="https://mcp.example.com/mcp"
            />
          </div>
          <div className="space-y-1.5">
            <Label>Authentication</Label>
            <ToggleGroup
              type="single"
              variant="outline"
              value={auth}
              onValueChange={(v) => v && setAuth(v as Auth)}
            >
              <ToggleGroupItem value="none">None</ToggleGroupItem>
              <ToggleGroupItem value="bearer">Bearer token</ToggleGroupItem>
              <ToggleGroupItem value="oauth">OAuth app</ToggleGroupItem>
            </ToggleGroup>
          </div>
          {auth === "bearer" && (
            <Input
              type="password"
              autoComplete="off"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="Access token"
            />
          )}
          {auth === "oauth" && (
            <div className="grid gap-2 sm:grid-cols-2">
              <Input
                value={clientId}
                onChange={(e) => setClientId(e.target.value)}
                placeholder="Client id"
              />
              <Input
                type="password"
                autoComplete="off"
                value={clientSecret}
                onChange={(e) => setClientSecret(e.target.value)}
                placeholder="Client secret"
              />
            </div>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} disabled={!ok || save.isPending}>
            {save.isPending && <Loader2 className="animate-spin" />} Register and use it
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
