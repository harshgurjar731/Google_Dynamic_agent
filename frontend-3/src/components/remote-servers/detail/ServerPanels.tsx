/**
 * Server detail panels: the configuration, a Brev instance's provisioning, a cloud instance's match
 * to its account, and pushing a tool to a tool server. Provisioning needs the Brev CLI logged in,
 * unless a stored token can log it in.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Cpu, Loader2, Lock, RefreshCw, Send } from "lucide-react";
import { toast } from "sonner";

import { toolsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { remoteServersApi, type CloudInstance, type RemoteServer } from "@/api/remoteServers";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

import { DeploymentLog } from "../Deployments";
import {
  AccountNotice,
  instanceSummary,
  matchInstance,
  useProviderAccount,
  useProviderCatalog,
} from "../ProviderAccounts";

export function ConfigurationCard({ server }: { server: RemoteServer }) {
  const catalog = useProviderCatalog();
  const provider = catalog.data?.providers.find((p) => p.id === server.provider);
  const label = (k: string) =>
    provider?.fields.find((f) => f.key === k)?.label ?? k.replace(/_/g, " ");
  const rows = Object.entries(server.config).filter(
    ([k, v]) => v != null && v !== "" && k !== "host_fingerprint",
  );
  return (
    <div className="space-y-3 text-sm">
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1">
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-muted-foreground">{label(k)}</dt>
            <dd className="font-mono text-xs break-all">
              {typeof v === "object" ? JSON.stringify(v) : String(v)}
            </dd>
          </div>
        ))}
        {server.config["host_fingerprint"] != null && (
          <div className="contents">
            <dt className="text-muted-foreground">Pinned host key</dt>
            <dd className="font-mono text-xs break-all">
              {String(server.config["host_fingerprint"])}
            </dd>
          </div>
        )}
      </dl>
      <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <Lock className="h-3.5 w-3.5" /> Stored secrets:
        {server.secrets_set.length
          ? server.secrets_set.map((k) => (
              <span key={k} className="rounded bg-muted px-1.5 py-0.5 font-mono">
                {label(k)}
              </span>
            ))
          : " none"}
      </p>
    </div>
  );
}

export function BrevInstanceCard({ server }: { server: RemoteServer }) {
  const qc = useQueryClient();
  const catalog = useProviderCatalog();
  const provider = catalog.data?.providers.find((p) => p.id === server.provider);
  const deployments = useQuery({
    queryKey: ["remote-servers", String(server.id), "deployments"],
    queryFn: () => remoteServersApi.deployments(server.id),
  });
  const last = (deployments.data ?? []).find((d) => d.kind === "provision");
  const [shown, setShown] = useState<number | null>(null);
  const provision = useMutation({
    mutationFn: () => remoteServersApi.provision(server.id),
    onSuccess: (d) => {
      toast.success("Provisioning started.");
      setShown(d.id);
      void qc.invalidateQueries({ queryKey: ["remote-servers", String(server.id)] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const id = shown ?? last?.id ?? null;
  return (
    <div className="space-y-3">
      {provider && <AccountNotice provider={provider} />}
      <div className="flex items-center gap-2 text-sm">
        <Cpu className="h-4 w-4 text-primary" />
        <span className="font-mono">{String(server.config["instance_name"] ?? "")}</span>
        <Button
          size="sm"
          variant="outline"
          className="ml-auto"
          disabled={provision.isPending}
          onClick={() => provision.mutate()}
        >
          {provision.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Re-provision
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        Creates the instance if it does not exist, then refreshes its SSH address and key. Use it
        after the instance restarts.
      </p>
      {id != null && <DeploymentLog id={id} title="Provisioning" />}
    </div>
  );
}

export function CloudInstanceCard({ server }: { server: RemoteServer }) {
  const qc = useQueryClient();
  const catalog = useProviderCatalog();
  const provider = catalog.data?.providers.find((p) => p.id === server.provider);
  const { account } = useProviderAccount(provider?.account ? provider.id : null);
  const update = useMutation({
    mutationFn: (i: CloudInstance) =>
      remoteServersApi.update(server.id, { config: { host: i.public_ip } }),
    onSuccess: (s) => {
      toast.success(`Host updated to ${String(s.config["host"] ?? "")}.`);
      void qc.invalidateQueries({ queryKey: ["remote-servers"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (!provider?.account) return null;
  const inst = (account?.instances ?? []).find((i) =>
    matchInstance(i, server.config, provider.account?.match ?? []),
  );
  return (
    <div className="space-y-2 text-sm">
      <AccountNotice provider={provider} />
      {account?.state === "logged_in" &&
        (inst ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs">{inst.name}</span>
            <span className="text-xs text-muted-foreground">{instanceSummary(inst)}</span>
            {inst.public_ip && inst.public_ip !== server.config["host"] && (
              <Button
                size="sm"
                variant="outline"
                className="ml-auto"
                disabled={update.isPending}
                onClick={() => update.mutate(inst)}
              >
                Use {inst.public_ip}
              </Button>
            )}
          </div>
        ) : (
          <p className="text-xs text-muted-foreground">
            No instance in the account matches this server’s settings.
          </p>
        ))}
    </div>
  );
}

export function PushToolPanel({ server }: { server: RemoteServer }) {
  const qc = useQueryClient();
  const tools = useQuery({ queryKey: ["tools"], queryFn: toolsApi.list });
  const [toolId, setToolId] = useState("");
  const send = useMutation({
    mutationFn: () => remoteServersApi.sendTool(server.id, toolId),
    onSuccess: (r) => {
      if (r.status === "sent") toast.success("Tool sent.");
      else toast.error(r.error || r.message || "The server did not accept the tool.");
      void qc.invalidateQueries({ queryKey: ["remote-servers", String(server.id), "deployments"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Select value={toolId} onValueChange={setToolId}>
        <SelectTrigger className="w-72">
          <SelectValue placeholder="Choose a tool" />
        </SelectTrigger>
        <SelectContent>
          {(tools.data ?? []).map((t) => (
            <SelectItem key={t.id} value={t.id}>
              {t.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <Button disabled={!toolId || send.isPending} onClick={() => send.mutate()}>
        {send.isPending ? <Loader2 className="animate-spin" /> : <Send />} Send tool
      </Button>
    </div>
  );
}
