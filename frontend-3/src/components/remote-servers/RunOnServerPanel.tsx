/**
 * Runs a deployed workflow on a server's worker. Uses the app's full run form when the workflow is
 * defined here, and raw JSON input otherwise. The server routes the run by the DEPLOYMENT_NAME in
 * the workflow's .env, so the execution shows up in this app's monitor like any other.
 */
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Loader2, Play } from "lucide-react";
import { toast } from "sonner";

import { workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { remoteServersApi, type RemoteServer } from "@/api/remoteServers";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { ExecutionMonitor } from "@/components/workflows/ExecutionMonitor";
import { WorkflowRunForm } from "@/components/workflows/runForm/WorkflowRunForm";
import { useExecutionStream } from "@/components/workflows/useExecutionStream";

function parseJsonInput(text: string): Record<string, unknown> {
  let value: unknown;
  try {
    value = JSON.parse(text || "{}");
  } catch {
    throw new Error("Input is not valid JSON.");
  }
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("Input must be a JSON object.");
  return value as Record<string, unknown>;
}

export function RunOnServerPanel({
  server,
  workflowName,
}: {
  server: Pick<RemoteServer, "id" | "name">;
  workflowName: string;
}) {
  const [executionId, setExecutionId] = useState<string | null>(null);
  const [json, setJson] = useState("{}");
  const definition = useQuery({
    queryKey: ["workflow", workflowName],
    queryFn: () => workflowsApi.get(workflowName),
    retry: false,
  });
  const stream = useExecutionStream(executionId);

  const run = useMutation({
    mutationFn: (input: Record<string, unknown>) =>
      remoteServersApi.runWorkflow(server.id, { workflow: workflowName, input }),
    onSuccess: (r) => {
      toast.success(`Started on ${server.name} (queue ${r.deployment_name || workflowName})`);
      for (const w of r.warnings ?? []) toast.warning(w);
      setExecutionId(r.execution_id);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const submitJson = () => {
    try {
      run.mutate(parseJsonInput(json));
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  return (
    <div className="space-y-4">
      {definition.isLoading ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading the workflow…
        </p>
      ) : definition.data ? (
        <WorkflowRunForm
          definition={definition.data}
          onSubmit={(payload) => run.mutate(payload)}
          submitting={run.isPending}
          submitLabel={`Run on ${server.name}`}
        />
      ) : (
        <div className="space-y-2">
          <p className="text-xs text-muted-foreground">
            This workflow is not defined in this app; give its input as JSON.
          </p>
          <Textarea
            rows={6}
            value={json}
            onChange={(e) => setJson(e.target.value)}
            className="font-mono text-xs"
            spellCheck={false}
          />
          <Button onClick={submitJson} disabled={run.isPending}>
            {run.isPending ? <Loader2 className="animate-spin" /> : <Play />} Run on {server.name}
          </Button>
        </div>
      )}
      {executionId && stream.detail && (
        <ExecutionMonitor
          detail={stream.detail}
          definition={definition.data ?? null}
          logs={stream.logs}
        />
      )}
      {executionId && !stream.detail && (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Waiting for the server's worker to pick up
          the run…
        </p>
      )}
    </div>
  );
}
