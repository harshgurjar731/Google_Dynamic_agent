/**
 * One compact card for who the server is and how it is doing: identity, address, a one-line health
 * summary and the server-level actions (check, edit, remove, provision).
 */
import { Activity, Copy, Loader2, Pencil, RefreshCw, Trash2 } from "lucide-react";
import { toast } from "sonner";

import type { RemoteServer } from "@/api/remoteServers";
import { Button } from "@/components/ui/button";

import { shortAddress } from "../ServerCard";
import { PurposeBadge, ServerStatusBadge, providerIconFor, timeAgo } from "../status";

function healthLine(server: RemoteServer): string {
  const c = server.last_check;
  if (!c) return "Not checked yet.";
  const bad =
    c.checks?.find((x) => x.status === "fail") ?? c.checks?.find((x) => x.status === "warn");
  if (!bad) return `All ${c.checks?.length ?? 0} checks passed ${timeAgo(server.last_checked_at)}.`;
  return `${bad.label}: ${bad.detail} (${timeAgo(server.last_checked_at)})`;
}

export function ServerHeader({
  server,
  onCheck,
  checking,
  onEdit,
  onRemove,
  onProvision,
  provisioning,
  canManage = true,
}: {
  server: RemoteServer;
  onCheck: () => void;
  checking?: boolean | undefined;
  onEdit?: (() => void) | undefined;
  onRemove?: (() => void) | undefined;
  onProvision?: (() => void) | undefined;
  provisioning?: boolean | undefined;
  canManage?: boolean | undefined;
}) {
  const address = shortAddress(server.url);
  const copy = () =>
    void navigator.clipboard
      .writeText(address)
      .then(() => toast.success("Address copied."))
      .catch(() => toast.error("Could not copy."));
  return (
    <div className="flex flex-wrap items-start gap-4 rounded-xl border border-border bg-card p-4">
      <span className="rounded-lg bg-muted p-2.5 text-primary">
        {providerIconFor(server.provider, "h-6 w-6")}
      </span>
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="truncate text-xl font-semibold">{server.name}</h1>
          <ServerStatusBadge status={server.last_status} />
          <PurposeBadge purpose={server.purpose} />
          <span className="text-xs text-muted-foreground">{server.provider_label}</span>
        </div>
        {address ? (
          <button
            type="button"
            onClick={copy}
            className="inline-flex items-center gap-1 font-mono text-xs text-muted-foreground hover:text-foreground"
          >
            {address} <Copy className="h-3 w-3" />
          </button>
        ) : (
          <p className="text-xs text-muted-foreground">No address yet.</p>
        )}
        {server.description && (
          <p className="text-sm text-muted-foreground">{server.description}</p>
        )}
        <p className="text-xs text-muted-foreground">{healthLine(server)}</p>
      </div>
      {canManage && (
        <div className="flex flex-wrap gap-1.5">
          <Button size="sm" variant="outline" disabled={checking} onClick={onCheck}>
            {checking ? <Loader2 className="animate-spin" /> : <Activity />} Check
          </Button>
          {onProvision && (
            <Button size="sm" variant="outline" disabled={provisioning} onClick={onProvision}>
              {provisioning ? <Loader2 className="animate-spin" /> : <RefreshCw />} Re-provision
            </Button>
          )}
          {onEdit && (
            <Button size="sm" variant="outline" onClick={onEdit}>
              <Pencil /> Edit
            </Button>
          )}
          {onRemove && (
            <Button size="sm" variant="ghost" className="text-red-400" onClick={onRemove}>
              <Trash2 /> Remove
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
