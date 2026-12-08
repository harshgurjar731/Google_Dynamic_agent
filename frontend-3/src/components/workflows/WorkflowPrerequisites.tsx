/**
 * What must be in place before a workflow can run, with how to fix each item. Re-checked on window
 * focus, so a user who left to fix something comes back to an up-to-date list. Fixing is building
 * work: someone who may only run the workflow is told who can, rather than shown a failing button.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import {
  AlertTriangle,
  CheckCircle2,
  Hammer,
  KeyRound,
  Loader2,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";

import { toolsApi, workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { Button } from "@/components/ui/button";
import { VaultSecretDialog } from "@/components/vault/VaultSecretDialog";
import { useAllowed } from "@/lib/policy";
import { cn } from "@/lib/utils";
import type { Prerequisite } from "@/types";

export function useWorkflowPrerequisites(name: string | null | undefined) {
  return useQuery({
    queryKey: QK.workflowPrerequisites(name ?? ""),
    queryFn: () => workflowsApi.prerequisites(name!),
    enabled: !!name,
    refetchOnWindowFocus: true,
    staleTime: 10_000,
  });
}

function VaultAction({ item, onSaved }: { item: Prerequisite; onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  const a = item.action!;
  if (a.id && a.to)
    return (
      <Button asChild size="xs" variant="outline">
        <Link to={a.to}>
          <KeyRound /> {a.label}
        </Link>
      </Button>
    );
  return (
    <>
      <Button size="xs" variant="outline" onClick={() => setOpen(true)}>
        <KeyRound /> {a.label}
      </Button>
      <VaultSecretDialog
        open={open}
        onOpenChange={setOpen}
        preset={{ name: a.name ?? "" }}
        onSaved={() => {
          setOpen(false);
          onSaved();
        }}
      />
    </>
  );
}

function PrerequisiteAction({
  workflowName,
  item,
  canBuild,
}: {
  workflowName: string;
  item: Prerequisite;
  canBuild: boolean;
}) {
  const qc = useQueryClient();
  const refresh = () =>
    void qc.invalidateQueries({ queryKey: QK.workflowPrerequisites(workflowName) });
  const rebuild = useMutation({
    mutationFn: () =>
      workflowsApi.rebuildActivity(workflowName, item.action!.step_id ?? item.step_id ?? ""),
    onSuccess: (r) => {
      if (r.status === "failed") toast.error(r.message ?? "The activity could not be built");
      else toast.success(r.message ?? "Activity built");
      refresh();
      void qc.invalidateQueries({ queryKey: QK.workflow(workflowName) });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const approve = useMutation({
    mutationFn: () => toolsApi.approve(item.action!.tool_id ?? ""),
    onSuccess: () => {
      toast.success("Approved");
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const a = item.action;
  if (!a || item.status === "met") return null;
  if (a.type === "link" && a.to)
    return (
      <Button asChild size="xs" variant="outline">
        <Link to={a.to}>{a.label}</Link>
      </Button>
    );
  if (!canBuild)
    return (
      <span className="text-[11px] text-muted-foreground">
        Ask someone who can build workflows to fix this.
      </span>
    );
  if (a.type === "rebuild")
    return (
      <Button
        size="xs"
        variant="outline"
        onClick={() => rebuild.mutate()}
        disabled={rebuild.isPending}
      >
        {rebuild.isPending ? <Loader2 className="animate-spin" /> : <Hammer />} {a.label}
      </Button>
    );
  if (a.type === "approve")
    return a.to ? (
      <Button asChild size="xs" variant="outline">
        <Link to={a.to}>
          <ShieldCheck /> {a.label}
        </Link>
      </Button>
    ) : (
      <Button
        size="xs"
        variant="outline"
        onClick={() => approve.mutate()}
        disabled={approve.isPending}
      >
        {approve.isPending ? <Loader2 className="animate-spin" /> : <ShieldCheck />} {a.label}
      </Button>
    );
  if (a.type === "vault") return <VaultAction item={item} onSaved={refresh} />;
  return null;
}

function PrerequisiteRow({
  workflowName,
  item,
  canBuild,
}: {
  workflowName: string;
  item: Prerequisite;
  canBuild: boolean;
}) {
  const Icon = item.status === "met" ? CheckCircle2 : item.blocking ? XCircle : AlertTriangle;
  const tone =
    item.status === "met" ? "text-emerald-400" : item.blocking ? "text-red-400" : "text-amber-400";
  return (
    <li className={cn("flex gap-2.5 rounded-lg px-2 py-2", item.status !== "met" && "bg-muted/30")}>
      <Icon className={cn("mt-0.5 h-4 w-4 shrink-0", tone)} />
      <div className="min-w-0 flex-1 space-y-1">
        <p className="text-sm">
          {item.title}
          {item.step_id && (
            <span className="ml-1.5 font-mono text-[11px] text-muted-foreground">
              {item.step_id}
            </span>
          )}
        </p>
        {item.detail && <p className="text-xs text-muted-foreground">{item.detail}</p>}
        {item.status !== "met" && (item.instructions?.length ?? 0) > 0 && (
          <ol className="list-decimal space-y-0.5 pl-4 text-xs text-muted-foreground">
            {item.instructions!.map((t, i) => (
              <li key={i}>{t}</li>
            ))}
          </ol>
        )}
        <PrerequisiteAction workflowName={workflowName} item={item} canBuild={canBuild} />
      </div>
    </li>
  );
}

export function WorkflowPrerequisites({
  name,
  showMet = false,
  className,
}: {
  name: string;
  showMet?: boolean;
  className?: string;
}) {
  const { data, isLoading, error } = useWorkflowPrerequisites(name);
  const allowed = useAllowed();
  const canBuild = allowed("PUT", `/api/workflows/${encodeURIComponent(name)}`);
  if (isLoading)
    return (
      <p className={cn("flex items-center gap-2 text-xs text-muted-foreground", className)}>
        <Loader2 className="h-3.5 w-3.5 animate-spin" /> Checking what this workflow needs…
      </p>
    );
  if (error || !data)
    return (
      <p className="text-xs text-red-400">
        Could not check the prerequisites: {errorMessage(error)}
      </p>
    );
  const items = showMet ? data.items : data.items.filter((i) => i.status !== "met");
  if (!items.length)
    return (
      <p className={cn("flex items-center gap-1.5 text-xs text-emerald-400", className)}>
        <CheckCircle2 className="h-3.5 w-3.5" /> Everything this workflow needs is in place.
      </p>
    );
  return (
    <section
      className={cn(
        "space-y-2 rounded-xl border border-border bg-card p-4",
        !data.ready && "border-amber-500/40",
        className,
      )}
    >
      <h3 className="text-sm font-semibold">
        {data.ready
          ? "Ready to run"
          : `${data.blocking_count ?? items.filter((i) => i.blocking).length} thing(s) to fix before it can run`}
      </h3>
      <ul className="space-y-1">
        {items.map((i) => (
          <PrerequisiteRow key={i.id} workflowName={name} item={i} canBuild={canBuild} />
        ))}
      </ul>
    </section>
  );
}
