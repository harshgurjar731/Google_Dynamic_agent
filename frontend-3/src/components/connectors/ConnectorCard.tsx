/**
 * A card for one connector: name, status pill, description and actions. The connectors list page
 * draws its own card, so this may be unused; it is kept for other lists.
 */
import type { ReactNode } from "react";
import { Plug } from "lucide-react";

import { GlassPanel } from "@/components/glass/GlassPanel";
import { Button } from "@/components/ui/button";
import { StatusPill } from "@/components/ui/StatusPill";
import type { StatusIdentity } from "@/lib/status";
import type { Connector } from "@/types";

const CONNECTED: StatusIdentity = {
  label: "Connected",
  className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  dot: "bg-emerald-400",
};
const SIGN_IN: StatusIdentity = {
  label: "Sign in",
  className: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  dot: "bg-amber-400",
};

export function ConnectorCard({
  connector,
  onOpen,
  actions,
}: {
  connector: Connector;
  onOpen?: (() => void) | undefined;
  actions?: ReactNode;
}) {
  return (
    <GlassPanel className="flex h-full flex-col gap-2">
      <div className="flex items-start gap-2.5">
        {connector.icon_url ? (
          <img src={connector.icon_url} alt="" className="h-8 w-8 rounded-md object-contain" />
        ) : (
          <span className="flex h-8 w-8 items-center justify-center rounded-md bg-muted">
            <Plug className="h-4 w-4" />
          </span>
        )}
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium">{connector.name}</p>
          {connector.server && (
            <p className="truncate font-mono text-[11px] text-muted-foreground">
              {connector.server}
            </p>
          )}
        </div>
        <StatusPill identity={connector.is_authenticated ? CONNECTED : SIGN_IN} />
      </div>
      {connector.description && (
        <p className="line-clamp-2 text-xs text-muted-foreground">{connector.description}</p>
      )}
      <div className="mt-auto flex items-center justify-end gap-1.5 pt-1">
        {actions}
        {onOpen && (
          <Button size="sm" variant="outline" onClick={onOpen}>
            Open
          </Button>
        )}
      </div>
    </GlassPanel>
  );
}
