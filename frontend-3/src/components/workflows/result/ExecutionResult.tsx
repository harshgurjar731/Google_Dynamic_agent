/**
 * The result section of the execution page: the answer (the step output meant for a person) as
 * markdown prose or labelled figures and tables; every other step's output one click away; the
 * raw payload always available. A new run starts on its own answer.
 */
import { useEffect, useMemo, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Braces, Copy } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import {
  asText,
  humaniseKey,
  isErrorEnvelope,
  resolveResult,
  type StepOutput,
} from "./resultModel";

export function formatScalar(v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number")
    return Number.isInteger(v)
      ? v.toLocaleString()
      : v.toLocaleString(undefined, { maximumFractionDigits: 4 });
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (typeof v === "string") return v;
  return JSON.stringify(v);
}

function Table({ rows }: { rows: Array<Record<string, unknown>> }) {
  const cols = Array.from(new Set(rows.flatMap((r) => Object.keys(r)))).filter((c) =>
    rows.some((r) => r[c] !== null && r[c] !== undefined && r[c] !== ""),
  );
  return (
    <div className="custom-scrollbar overflow-auto rounded-lg border border-border">
      <table className="w-full text-xs">
        <thead className="bg-muted/40 text-left text-muted-foreground">
          <tr>
            {cols.map((c) => (
              <th key={c} className="px-2.5 py-1.5 font-medium">
                {humaniseKey(c)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-t border-border">
              {cols.map((c) => (
                <td key={c} className="px-2.5 py-1.5 align-top">
                  {formatScalar(r[c])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Prose({ text, className }: { text: string; className?: string | undefined }) {
  return (
    <div className={cn("markdown-body", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
    </div>
  );
}

export function DataView({ value, depth = 0 }: { value: unknown; depth?: number }): ReactNode {
  if (typeof value === "string")
    return value.length > 120 || value.includes("\n") ? (
      <Prose text={value} />
    ) : (
      <p className="text-sm">{value}</p>
    );
  if (value === null || typeof value !== "object")
    return <p className="font-mono text-sm">{formatScalar(value)}</p>;
  if (Array.isArray(value)) {
    if (!value.length) return <p className="text-xs text-muted-foreground">Empty list</p>;
    if (value.every((v) => v && typeof v === "object" && !Array.isArray(v)))
      return <Table rows={value as Array<Record<string, unknown>>} />;
    return (
      <ul className="list-disc space-y-0.5 pl-5 text-sm">
        {value.map((v, i) => (
          <li key={i}>
            {typeof v === "object" ? <DataView value={v} depth={depth + 1} /> : formatScalar(v)}
          </li>
        ))}
      </ul>
    );
  }
  const entries = Object.entries(value as Record<string, unknown>);
  if (depth > 3) return <pre className="font-mono text-xs">{JSON.stringify(value, null, 2)}</pre>;
  return (
    <dl className="grid gap-x-4 gap-y-2 sm:grid-cols-[minmax(8rem,auto)_1fr]">
      {entries.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-xs text-muted-foreground">{humaniseKey(k)}</dt>
          <dd className="min-w-0">
            {v && typeof v === "object" ? (
              <DataView value={v} depth={depth + 1} />
            ) : (
              <span className="text-sm">{formatScalar(v)}</span>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Section({
  title,
  actions,
  children,
}: {
  title: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="space-y-3 rounded-xl border border-border bg-card p-4">
      <header className="flex items-center gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        <div className="ml-auto flex items-center gap-1">{actions}</div>
      </header>
      {children}
    </section>
  );
}

export function ExecutionResult({
  result,
  executionId,
}: {
  result: unknown;
  executionId?: string | null | undefined;
}) {
  const resolved = useMemo(() => resolveResult(result), [result]);
  const [picked, setPicked] = useState<string | null>(null);
  const [raw, setRaw] = useState(false);
  useEffect(() => {
    setPicked(null);
    setRaw(false);
  }, [executionId]);
  if (resolved.kind === "empty") return null;
  const shown: StepOutput | null =
    (picked ? resolved.steps.find((s) => s.stepId === picked) : null) ?? resolved.answer;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(
        raw ? JSON.stringify(result, null, 2) : asText(shown?.value),
      );
      toast.success("Result copied");
    } catch {
      toast.error("Could not copy");
    }
  };
  return (
    <Section
      title="Result"
      actions={
        <>
          <Button size="xs" variant={raw ? "secondary" : "ghost"} onClick={() => setRaw((r) => !r)}>
            <Braces /> Raw
          </Button>
          <Button size="xs" variant="ghost" onClick={() => void copy()}>
            <Copy /> Copy
          </Button>
        </>
      }
    >
      {resolved.steps.length > 1 && !raw && (
        <div className="flex flex-wrap gap-1">
          {resolved.steps.map((s) => (
            <button
              key={s.stepId}
              type="button"
              onClick={() => setPicked(s.stepId)}
              className={cn(
                "rounded-full border px-2 py-0.5 font-mono text-[11px]",
                shown?.stepId === s.stepId
                  ? "border-primary/50 bg-primary/10 text-foreground"
                  : "border-border text-muted-foreground hover:bg-accent/40",
              )}
            >
              {s.stepId}
              {s.stepId === resolved.answer?.stepId ? " · answer" : ""}
            </button>
          ))}
        </div>
      )}
      {raw ? (
        <pre className="custom-scrollbar max-h-[32rem] overflow-auto rounded-lg bg-muted/40 p-3 font-mono text-xs">
          {JSON.stringify(result, null, 2)}
        </pre>
      ) : shown ? (
        isErrorEnvelope(shown.value) ? (
          <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-3 text-sm text-red-300">
            {asText(
              (shown.value as Record<string, unknown>)["error"] ??
                (shown.value as Record<string, unknown>)["message"],
            )}
          </div>
        ) : (
          <DataView value={shown.value} />
        )
      ) : null}
    </Section>
  );
}
