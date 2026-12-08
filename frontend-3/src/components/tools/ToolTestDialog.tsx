/**
 * Runs one tool or activity version by hand with proper parameters. The form is built from the
 * input schema; picking a worked example prefills it and compares the result with the expected
 * output. A failed run can go straight to "Rebuild from this failure".
 */
import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, Hammer, Loader2, Play, XCircle } from "lucide-react";

import { toolsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { CodeBlock } from "@/components/shared/CodeBlock";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { formatDuration } from "@/lib/status";
import { cn } from "@/lib/utils";
import type { Tool, ToolTestOutcome, ToolTestResult } from "@/types";

import { inputSchemaOf, paramFields, toArguments, valuesFrom, type ParamField } from "./paramForm";

/** What "Rebuild from this failure" starts from. Also handed over by lib/rebuildHandoff. */
export interface RebuildPrefill {
  error: string;
  input?: Record<string, unknown> | undefined;
  expected?: unknown;
  /** What to improve, e.g. where the failure was seen. */
  comment?: string | undefined;
}

const NO_EXAMPLE = "__none__";

const OUTCOME: Record<ToolTestOutcome, { label: string; tone: string }> = {
  passed: { label: "Matched the expected output", tone: "text-emerald-400" },
  succeeded: { label: "Ran successfully", tone: "text-emerald-400" },
  wrong_output: { label: "Wrong output", tone: "text-amber-400" },
  returned_error: { label: "Returned an error", tone: "text-red-400" },
  call_failed: { label: "The call failed", tone: "text-red-400" },
};

export function ParamInput({
  field,
  value,
  error,
  onChange,
}: {
  field: ParamField;
  value: string;
  error?: string | undefined;
  onChange: (v: string) => void;
}) {
  const id = `param-${field.name}`;
  return (
    <div className="space-y-1">
      <Label htmlFor={id} className="flex items-center gap-1.5 font-mono text-xs">
        {field.name}
        {field.required && <span className="text-red-400">*</span>}
        <span className="font-sans text-[10px] font-normal text-muted-foreground">
          {field.type}
        </span>
      </Label>
      {field.type === "boolean" ? (
        <Switch
          id={id}
          checked={value === "true"}
          onCheckedChange={(c) => onChange(c ? "true" : "false")}
        />
      ) : field.type === "enum" ? (
        <Select
          value={value || NO_EXAMPLE}
          onValueChange={(v) => onChange(v === NO_EXAMPLE ? "" : v)}
        >
          <SelectTrigger id={id} className="h-8">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {!field.required && <SelectItem value={NO_EXAMPLE}>(not set)</SelectItem>}
            {(field.options ?? []).map((o) => (
              <SelectItem key={o} value={o}>
                {o}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : field.type === "json" ? (
        <Textarea
          id={id}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="min-h-[72px] font-mono text-xs"
          placeholder="JSON"
        />
      ) : (
        <Input
          id={id}
          value={value}
          inputMode={field.type === "string" ? undefined : "decimal"}
          onChange={(e) => onChange(e.target.value)}
          className="h-8 font-mono text-xs"
        />
      )}
      {field.description && (
        <p className="text-[11px] text-muted-foreground">{field.description}</p>
      )}
      {error && <p className="text-[11px] text-red-400">{error}</p>}
    </div>
  );
}

function pretty(v: unknown): string {
  if (v === undefined) return "";
  return typeof v === "string" ? v : JSON.stringify(v, null, 2);
}

export function TestResultView({
  result,
  onRebuild,
}: {
  result: ToolTestResult;
  onRebuild?: (() => void) | undefined;
}) {
  const meta = OUTCOME[result.outcome] ?? { label: result.outcome, tone: "text-muted-foreground" };
  const Icon = result.ok
    ? CheckCircle2
    : result.outcome === "wrong_output"
      ? AlertTriangle
      : XCircle;
  return (
    <div className="space-y-2 rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className={cn("flex items-center gap-1.5 text-sm font-medium", meta.tone)}>
          <Icon className="h-4 w-4" /> {meta.label}
        </span>
        <span className="text-[11px] text-muted-foreground tabular-nums">
          v{result.version ?? "?"} · {formatDuration(result.duration_ms)}
        </span>
      </div>
      {result.error && <p className="text-xs break-words text-red-400">{result.error}</p>}
      {result.mismatch && <p className="text-xs break-words text-amber-400">{result.mismatch}</p>}
      {!!result.missing_fields?.length && (
        <p className="text-xs text-amber-400">
          Missing from the output: {result.missing_fields.join(", ")}
        </p>
      )}
      {result.result !== undefined && (
        <div>
          <p className="mb-1 text-[11px] text-muted-foreground uppercase">Result</p>
          <CodeBlock code={pretty(result.result)} maxHeight={220} />
        </div>
      )}
      {result.expected !== undefined && result.expected !== null && !result.ok && (
        <div>
          <p className="mb-1 text-[11px] text-muted-foreground uppercase">Expected</p>
          <CodeBlock code={pretty(result.expected)} maxHeight={160} />
        </div>
      )}
      {!result.ok && onRebuild && (
        <Button size="sm" variant="outline" onClick={onRebuild}>
          <Hammer /> Rebuild from this failure
        </Button>
      )}
    </div>
  );
}

/** The text of a failure, for the rebuild dialog. */
function failureText(r: ToolTestResult): string {
  const parts = [
    r.error,
    r.mismatch,
    r.missing_fields?.length ? `Missing fields: ${r.missing_fields.join(", ")}` : "",
  ];
  return parts.filter(Boolean).join("\n") || OUTCOME[r.outcome]?.label || r.outcome;
}

export function ToolTestDialog({
  tool,
  open,
  onOpenChange,
  onRebuild,
}: {
  tool: Tool;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRebuild?: ((prefill: RebuildPrefill) => void) | undefined;
}) {
  const fields = useMemo(() => paramFields(inputSchemaOf(tool)), [tool]);
  const examples = tool.spec?.examples ?? [];
  const sideEffects = String(tool.spec?.side_effects ?? tool.side_effects ?? "none");
  const risky = sideEffects === "write" || sideEffects === "delete";

  const [values, setValues] = useState<Record<string, string>>(() => valuesFrom(fields));
  const [example, setExample] = useState<number | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [confirmed, setConfirmed] = useState(false);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<ToolTestResult | null>(null);
  const [refused, setRefused] = useState<string | null>(null);

  // A fresh form for each opening and each version.
  useEffect(() => {
    if (!open) return;
    setValues(valuesFrom(fields));
    setExample(null);
    setErrors({});
    setConfirmed(false);
    setResult(null);
    setRefused(null);
  }, [open, fields, tool.id]);

  const pickExample = (raw: string) => {
    if (raw === NO_EXAMPLE) {
      setExample(null);
      return;
    }
    const i = Number(raw);
    setExample(i);
    setValues(valuesFrom(fields, examples[i]?.input ?? {}));
    setErrors({});
  };

  const run = async () => {
    const { args, errors: errs } = toArguments(fields, values);
    setErrors(errs);
    if (Object.keys(errs).length) return;
    setRunning(true);
    setRefused(null);
    setResult(null);
    try {
      setResult(
        await toolsApi.test(tool.id, {
          arguments: args,
          example_index: example,
          allow_side_effects: risky && confirmed,
        }),
      );
    } catch (e) {
      setRefused(errorMessage(e));
    } finally {
      setRunning(false);
    }
  };

  const rebuild =
    onRebuild && result && !result.ok
      ? () =>
          onRebuild({
            error: failureText(result),
            input: result.arguments,
            expected: result.expected ?? undefined,
          })
      : undefined;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            Test <span className="font-mono">{tool.name}</span>
            {tool.version ? (
              <span className="ml-1.5 text-sm text-muted-foreground">v{tool.version}</span>
            ) : null}
          </DialogTitle>
          <DialogDescription>
            Run this version once with the arguments below. Nothing else changes.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          {examples.length > 0 && (
            <div className="space-y-1">
              <Label className="text-xs">Worked example</Label>
              <Select
                value={example === null ? NO_EXAMPLE : String(example)}
                onValueChange={pickExample}
              >
                <SelectTrigger className="h-8">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NO_EXAMPLE}>None: my own arguments</SelectItem>
                  {examples.map((ex, i) => (
                    <SelectItem key={i} value={String(i)}>
                      Example {i + 1}
                      {ex.note ? `: ${ex.note}` : ""}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {example !== null && (
                <p className="text-[11px] text-muted-foreground">
                  The result is compared with this example's output.
                </p>
              )}
            </div>
          )}

          {fields.length === 0 ? (
            <p className="text-sm text-muted-foreground">This version takes no arguments.</p>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              {fields.map((f) => (
                <ParamInput
                  key={f.name}
                  field={f}
                  value={values[f.name] ?? ""}
                  error={errors[f.name]}
                  onChange={(v) => setValues((s) => ({ ...s, [f.name]: v }))}
                />
              ))}
            </div>
          )}

          {risky && (
            <label className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/5 p-2.5 text-xs">
              <Checkbox
                checked={confirmed}
                onCheckedChange={(c) => setConfirmed(c === true)}
                className="mt-0.5"
              />
              <span>
                This version declares <b>{sideEffects}</b> side effects, so a test run changes real
                data. Run it anyway.
              </span>
            </label>
          )}

          {refused && (
            <p className="rounded-md border border-red-500/30 bg-red-500/5 p-2.5 text-xs text-red-400">
              {refused}
            </p>
          )}
          {result && <TestResultView result={result} onRebuild={rebuild} />}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Close
          </Button>
          <Button onClick={() => void run()} disabled={running || (risky && !confirmed)}>
            {running ? <Loader2 className="animate-spin" /> : <Play />} Run
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
