/**
 * Rebuilds a tool or activity version from an error seen while running it. The user pastes the
 * error, says what to improve, and optionally gives the failing input and the expected output.
 *
 * The rebuild runs in the background (`/api/runs/rebuild`): the new version must reproduce its
 * examples and run the failing input, or it is rolled back and the current version stays active.
 * Each opening resumes a rebuild already in progress for this tool, otherwise it starts from the
 * prefill. A finished rebuild changes the version list and possibly workflows, so both are refreshed.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Clock, Hammer, Loader2, Square, XCircle } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { runsApi } from "@/api/runs";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { stopRun, trackStartedRun } from "@/lib/runs/connections";
import { useRunningRebuild } from "@/lib/runs/synthesis";
import { useElapsed, useRunView } from "@/lib/runs/useRun";
import { formatDuration } from "@/lib/status";
import type { TrackedRun } from "@/stores/runs";
import type { Tool } from "@/types";

import { inputSchemaOf, paramFields, toArguments, valuesFrom } from "./paramForm";
import { ParamInput, type RebuildPrefill } from "./ToolTestDialog";

/** Parses optional JSON: empty is `undefined`, invalid is an error. */
export function parseJson(text: string): { value?: unknown; error?: string } {
  const t = text.trim();
  if (!t) return {};
  try {
    return { value: JSON.parse(t) };
  } catch (e) {
    return { error: e instanceof Error ? e.message : "Not valid JSON" };
  }
}

export function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string | undefined;
  children: ReactNode;
}) {
  return (
    <div className="space-y-1">
      <Label className="text-xs">{label}</Label>
      {children}
      {hint && <p className="text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

interface RebuildResult {
  status?: "approved" | "pending_approval" | "failed" | string;
  resolution?: string;
  message?: string;
  tool_name?: string | null;
  version?: string | number | null;
  rolled_back?: boolean;
  issues?: string[];
  previous_version?: string | number | null;
  repinned?: { workflow_name: string; steps?: string[]; is_deployed?: boolean }[];
}

export function RebuildProgress({ run, onClose }: { run: TrackedRun; onClose: () => void }) {
  const live = run.status === "running";
  const elapsed = useElapsed(run.created_at, live, run.finished_at ?? run.updated_at);
  const result = (run.result ?? {}) as RebuildResult;
  const fraction = run.progress?.fraction;

  if (live)
    return (
      <div className="space-y-3">
        <div className="flex items-center justify-between gap-2 text-sm">
          <span className="flex items-center gap-2">
            <Loader2 className="h-4 w-4 animate-spin text-primary" />
            {run.progress?.label ?? "Rebuilding…"}
          </span>
          <span className="flex items-center gap-1 text-xs text-muted-foreground tabular-nums">
            <Clock className="h-3 w-3" /> {formatDuration(elapsed)}
          </span>
        </div>
        <Progress value={typeof fraction === "number" ? Math.round(fraction * 100) : undefined} />
        {run.progress?.note && <p className="text-xs text-muted-foreground">{run.progress.note}</p>}
        <p className="text-[11px] text-muted-foreground">
          It keeps running if you close this dialog; reopen it from this page or the notification.
        </p>
        <Button size="sm" variant="outline" onClick={() => void stopRun(run.id)}>
          <Square /> Stop
        </Button>
      </div>
    );

  const ok = run.status === "completed" && result.status !== "failed" && !result.rolled_back;
  const pending = result.status === "pending_approval";
  return (
    <div className="space-y-3">
      <p
        className={`flex items-center gap-2 text-sm font-medium ${ok ? "text-emerald-400" : "text-red-400"}`}
      >
        {ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
        {ok
          ? pending
            ? `Version ${result.version ?? ""} built; it waits for approval.`
            : `Version ${result.version ?? ""} is now active.`
          : "The rebuild did not produce a working version. The current version stays active."}
      </p>
      {(result.message || run.error) && (
        <p className="text-xs break-words text-muted-foreground">{result.message ?? run.error}</p>
      )}
      {!!result.issues?.length && (
        <ul className="list-disc space-y-0.5 pl-4 text-xs text-muted-foreground">
          {result.issues.map((i) => (
            <li key={i}>{i}</li>
          ))}
        </ul>
      )}
      {result.previous_version != null && ok && (
        <p className="text-xs text-muted-foreground">
          Replaces version {String(result.previous_version)}.
        </p>
      )}
      {!!result.repinned?.length && (
        <div className="text-xs">
          <p className="mb-1 text-muted-foreground">Workflows moved to the new version:</p>
          <ul className="space-y-0.5">
            {result.repinned.map((w) => (
              <li key={w.workflow_name} className="font-mono">
                {w.workflow_name}
                {w.steps?.length ? (
                  <span className="text-muted-foreground"> ({w.steps.join(", ")})</span>
                ) : null}
                {w.is_deployed ? (
                  <span className="ml-1 font-sans text-amber-400">
                    deployed: redeploy to use it
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      )}
      <Button size="sm" variant="outline" onClick={onClose}>
        Close
      </Button>
    </div>
  );
}

export function RebuildFromErrorDialog({
  tool,
  open,
  onOpenChange,
  prefill,
  runId: openRunId,
}: {
  tool: Tool;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  prefill?: RebuildPrefill | null | undefined;
  /** Show this rebuild run instead of the form (opened from its notice or a toast). */
  runId?: string | null | undefined;
}) {
  const qc = useQueryClient();
  const running = useRunningRebuild(tool);
  const fields = useMemo(() => paramFields(inputSchemaOf(tool)), [tool]);
  const noun = tool.purpose === "activity" ? "activity" : "tool";

  const [runId, setRunId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [comment, setComment] = useState("");
  const [withInput, setWithInput] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [expected, setExpected] = useState("");
  const [expectedError, setExpectedError] = useState<string | null>(null);
  const [updateWorkflows, setUpdateWorkflows] = useState(true);
  const [starting, setStarting] = useState(false);

  // Each opening: a given run, else a rebuild in progress, else the form from the prefill.
  useEffect(() => {
    if (!open) return;
    const resume = openRunId ?? running?.id ?? null;
    setRunId(resume);
    if (resume) return;
    setError(prefill?.error ?? "");
    setComment(prefill?.comment ?? "");
    setWithInput(!!prefill?.input);
    setValues(valuesFrom(fields, prefill?.input ?? null));
    setFieldErrors({});
    setExpected(prefill?.expected === undefined ? "" : JSON.stringify(prefill.expected, null, 2));
    setExpectedError(null);
    setUpdateWorkflows(true);
    // Only on opening: a rebuild starting later is shown through runId.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, openRunId]);

  const { run } = useRunView(open ? runId : null);

  // A finished rebuild refreshes the versions and the workflows that may have been repinned.
  const settled = useRef<string | null>(null);
  useEffect(() => {
    if (!run || run.status === "running" || settled.current === run.id) return;
    settled.current = run.id;
    void qc.invalidateQueries({ queryKey: QK.tools() });
    void qc.invalidateQueries({ queryKey: ["workflows"] });
    void qc.invalidateQueries({ queryKey: ["workflow"] });
  }, [run, qc]);

  const start = async () => {
    if (!error.trim()) return;
    let failing: Record<string, unknown> | null = null;
    if (withInput && fields.length) {
      const { args, errors } = toArguments(fields, values);
      setFieldErrors(errors);
      if (Object.keys(errors).length) return;
      failing = args;
    }
    const exp = parseJson(expected);
    setExpectedError(exp.error ?? null);
    if (exp.error) return;
    setStarting(true);
    try {
      const started = await runsApi.startRebuild({
        tool_id: tool.id,
        error: error.trim(),
        comment: comment.trim(),
        failing_input: failing,
        ...(exp.value !== undefined ? { expected_output: exp.value } : {}),
        update_workflows: updateWorkflows,
      });
      trackStartedRun(started, { seen: true });
      setRunId(started.id);
    } catch (e) {
      toast.error(`Could not start the rebuild: ${errorMessage(e)}`);
    } finally {
      setStarting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Hammer className="h-4 w-4" /> Rebuild <span className="font-mono">{tool.name}</span>{" "}
            from an error
          </DialogTitle>
          <DialogDescription>
            A new version of this {noun} is generated to fix the error. It must reproduce its worked
            examples and run the failing input, or it is rolled back and version{" "}
            {tool.version ?? "current"} stays active.
          </DialogDescription>
        </DialogHeader>

        {runId && run ? (
          <RebuildProgress run={run} onClose={() => onOpenChange(false)} />
        ) : runId ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading the rebuild…
          </p>
        ) : (
          <>
            <div className="space-y-4">
              <Field label="The error" hint="Paste the message or traceback as it appeared.">
                <Textarea
                  value={error}
                  onChange={(e) => setError(e.target.value)}
                  className="min-h-[96px] font-mono text-xs"
                  autoFocus
                />
              </Field>
              <Field label="What to improve (optional)">
                <Textarea
                  value={comment}
                  onChange={(e) => setComment(e.target.value)}
                  className="min-h-[60px] text-sm"
                  placeholder="e.g. accept dates in either format; return an empty list instead of failing"
                />
              </Field>
              {fields.length > 0 && (
                <div className="space-y-2">
                  <label className="flex items-center gap-2 text-xs">
                    <Switch checked={withInput} onCheckedChange={setWithInput} /> Give the failing
                    input
                  </label>
                  {withInput && (
                    <div className="grid gap-3 rounded-md border border-border p-3 sm:grid-cols-2">
                      {fields.map((f) => (
                        <ParamInput
                          key={f.name}
                          field={f}
                          value={values[f.name] ?? ""}
                          error={fieldErrors[f.name]}
                          onChange={(v) => setValues((s) => ({ ...s, [f.name]: v }))}
                        />
                      ))}
                    </div>
                  )}
                </div>
              )}
              <Field
                label="Expected output (optional JSON)"
                hint="What the failing input should have returned."
              >
                <Textarea
                  value={expected}
                  onChange={(e) => setExpected(e.target.value)}
                  className="min-h-[60px] font-mono text-xs"
                />
                {expectedError && <p className="text-[11px] text-red-400">{expectedError}</p>}
              </Field>
              <label className="flex items-center gap-2 text-xs">
                <Switch checked={updateWorkflows} onCheckedChange={setUpdateWorkflows} />
                Move workflows that use version {tool.version ?? "this"} to the new version
              </label>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button onClick={() => void start()} disabled={starting || !error.trim()}>
                {starting ? <Loader2 className="animate-spin" /> : <Hammer />} Rebuild
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
