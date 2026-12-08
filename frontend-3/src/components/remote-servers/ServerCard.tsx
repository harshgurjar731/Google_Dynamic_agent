/**
 * One remote server on the list page: name, address, purpose, provider, status, and quick check
 * and remove. Also the "Add server" card.
 */
import { useState } from "react";
import { Link } from "@tanstack/react-router";
import { useQueryClient } from "@tanstack/react-query";
import { Activity, Loader2, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { remoteServersApi, type RemoteServer } from "@/api/remoteServers";
import { Button } from "@/components/ui/button";

import { PurposeBadge, ServerStatusBadge, providerIconFor, timeAgo } from "./status";

export const shortAddress = (url: string | null | undefined) =>
  (url ?? "").replace(/^[a-z]+:\/\//i, "").replace(/\/$/, "");

export function ServerCard({
  server,
  canManage = true,
}: {
  server: RemoteServer;
  canManage?: boolean | undefined;
}) {
  const qc = useQueryClient();
  const [busy, setBusy] = useState<null | "check" | "remove">(null);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["remote-servers"] });

  const check = async () => {
    setBusy("check");
    try {
      const r = await remoteServersApi.check(server.id);
      if (r.status === "healthy") toast.success(`${server.name} is healthy.`);
      else {
        const first =
          r.checks.find((c) => c.status === "fail") ?? r.checks.find((c) => c.status === "warn");
        toast.warning(
          `${server.name}: ${r.status}${first ? ` — ${first.label}: ${first.detail}` : ""}`,
        );
      }
      refresh();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    if (
      !window.confirm(
        `Remove ${server.name}? Its stored credentials are deleted; nothing on the server changes.`,
      )
    )
      return;
    setBusy("remove");
    try {
      await remoteServersApi.remove(server.id);
      toast.success(`Removed ${server.name}.`);
      refresh();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="group relative flex flex-col gap-3 rounded-xl border border-border bg-card p-4 transition hover:border-primary/40">
      <Link
        to={"/remote-servers/$id" as never}
        params={{ id: String(server.id) } as never}
        className="absolute inset-0 rounded-xl"
        aria-label={`Open ${server.name}`}
      />
      <div className="flex items-start gap-3">
        <span className="rounded-lg bg-muted p-2 text-primary">
          {providerIconFor(server.provider, "h-5 w-5")}
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-semibold">{server.name}</p>
          <p className="truncate font-mono text-xs text-muted-foreground">
            {shortAddress(server.url) || "No address yet"}
          </p>
        </div>
        <ServerStatusBadge status={server.last_status} />
      </div>
      {server.description && (
        <p className="line-clamp-2 text-sm text-muted-foreground">{server.description}</p>
      )}
      <div className="mt-auto flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <PurposeBadge purpose={server.purpose} />
        <span>{server.provider_label}</span>
        <span className="ml-auto">checked {timeAgo(server.last_checked_at)}</span>
      </div>
      {canManage && (
        <div className="relative z-10 flex gap-1.5">
          <Button size="sm" variant="outline" disabled={!!busy} onClick={() => void check()}>
            {busy === "check" ? <Loader2 className="animate-spin" /> : <Activity />} Check
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="text-red-400"
            disabled={!!busy}
            onClick={() => void remove()}
          >
            {busy === "remove" ? <Loader2 className="animate-spin" /> : <Trash2 />} Remove
          </Button>
        </div>
      )}
    </div>
  );
}

export function AddServerCard() {
  return (
    <Link
      to={"/remote-servers/new" as never}
      className="flex min-h-[180px] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border text-muted-foreground transition hover:border-primary/50 hover:text-foreground"
    >
      <Plus className="h-6 w-6" />
      <span className="font-medium">Add server</span>
      <span className="text-xs">A VM for workflows, or an endpoint for tools</span>
    </Link>
  );
}
