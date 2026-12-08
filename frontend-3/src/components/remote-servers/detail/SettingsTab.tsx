/** The server's settings tab: its configuration, its diagnostics, its provisioning log, and removal. */
import { useQuery } from "@tanstack/react-query";
import { Activity, Cloud, Loader2, Settings2, Stethoscope, Trash2 } from "lucide-react";

import { remoteServersApi, type RemoteServer } from "@/api/remoteServers";
import { SectionCard } from "@/components/shared/SectionCard";
import { Button } from "@/components/ui/button";

import { CheckReportView } from "../CheckReportView";
import { useProviderCatalog } from "../ProviderAccounts";
import { BrevInstanceCard, CloudInstanceCard, ConfigurationCard } from "./ServerPanels";

export function SettingsTab({
  server,
  onCheck,
  checking,
  onEdit,
  onRemove,
  canManage = true,
}: {
  server: RemoteServer;
  onCheck: () => void;
  checking?: boolean | undefined;
  onEdit?: (() => void) | undefined;
  onRemove?: (() => void) | undefined;
  canManage?: boolean | undefined;
}) {
  const catalog = useProviderCatalog();
  const provider = catalog.data?.providers.find((p) => p.id === server.provider);
  const deployments = useQuery({
    queryKey: ["remote-servers", String(server.id), "deployments"],
    queryFn: () => remoteServersApi.deployments(server.id),
    enabled: !!provider?.provisioned,
  });
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <SectionCard
        icon={Settings2}
        title="Configuration"
        actions={
          canManage && onEdit ? (
            <Button size="sm" variant="outline" onClick={onEdit}>
              Edit
            </Button>
          ) : undefined
        }
      >
        <ConfigurationCard server={server} />
      </SectionCard>
      <SectionCard
        icon={Stethoscope}
        title="Diagnostics"
        actions={
          canManage ? (
            <Button size="sm" variant="outline" disabled={checking} onClick={onCheck}>
              {checking ? <Loader2 className="animate-spin" /> : <Activity />} Run checks
            </Button>
          ) : undefined
        }
      >
        <CheckReportView report={server.last_check} />
      </SectionCard>
      {provider?.provisioned ? (
        <SectionCard icon={Cloud} title="Provisioning" className="lg:col-span-2">
          <BrevInstanceCard server={server} />
          {!deployments.data?.some((d) => d.kind === "provision") && (
            <p className="mt-2 text-xs text-muted-foreground">Not provisioned yet.</p>
          )}
        </SectionCard>
      ) : provider?.account ? (
        <SectionCard icon={Cloud} title="Cloud instance" className="lg:col-span-2">
          <CloudInstanceCard server={server} />
        </SectionCard>
      ) : null}
      {canManage && onRemove && (
        <SectionCard icon={Trash2} title="Remove this server" className="lg:col-span-2">
          <div className="flex items-center gap-3">
            <p className="flex-1 text-sm text-muted-foreground">
              Deletes the server and its stored credentials from the platform. Nothing on the server
              itself changes.
            </p>
            <Button variant="destructive" onClick={onRemove}>
              <Trash2 /> Remove
            </Button>
          </div>
        </SectionCard>
      )}
    </div>
  );
}
