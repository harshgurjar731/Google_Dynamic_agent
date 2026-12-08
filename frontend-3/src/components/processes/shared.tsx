/** Small pieces shared by the Processes page, the Settings template section and the orchestration pages' process controls. */
import { useRef, useState, type ReactNode } from "react";
import { Download, FileJson, Upload } from "lucide-react";
import { toast } from "sonner";

import { downloadFrom, errorMessage } from "@/api/client";
import { processesApi } from "@/api/processes";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";

export async function downloadTemplate(
  id: number | null,
  kind: "schema" | "example" = "schema",
): Promise<void> {
  try {
    await downloadFrom(
      processesApi.templateDownloadUrl(id ?? "default", kind),
      `process-template-${kind}.json`,
    );
  } catch (e) {
    toast.error(`Download failed: ${errorMessage(e)}`);
  }
}

export async function downloadTemplateFor(
  conceptId: string,
  kind: "schema" | "example" = "schema",
): Promise<void> {
  try {
    await downloadFrom(
      processesApi.templateForDownloadUrl(conceptId, kind),
      `process-template-${kind}.json`,
    );
  } catch (e) {
    toast.error(`Download failed: ${errorMessage(e)}`);
  }
}

export function TemplateDownloadMenu({
  conceptId,
  templateId,
  label = "Template",
}: {
  conceptId?: string | null | undefined;
  templateId?: number | null | undefined;
  label?: string;
}) {
  const get = (kind: "schema" | "example") =>
    conceptId ? downloadTemplateFor(conceptId, kind) : downloadTemplate(templateId ?? null, kind);
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant="outline">
          <Download /> {label}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuItem onSelect={() => void get("schema")}>
          Schema (JSON Schema)
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => void get("example")}>Filled-in example</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function TemplateLine({
  template,
}: {
  template?:
    | { name?: string | null; version?: string | number | null; inherited?: boolean }
    | null
    | undefined;
}) {
  if (!template?.name) return null;
  return (
    <p className="text-[11px] text-muted-foreground">
      Checked against <span className="text-foreground">{template.name}</span>
      {template.version != null ? ` v${template.version}` : ""}
      {template.inherited ? " (inherited)" : ""}
    </p>
  );
}

const STATUS_TONE: Record<string, string> = {
  valid: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  invalid: "bg-red-500/15 text-red-300 border-red-500/30",
  stale: "bg-amber-500/15 text-amber-300 border-amber-500/30",
};

export function DocumentStatusBadge({
  status,
  active,
}: {
  status: string;
  active?: boolean | undefined;
}) {
  return (
    <span className="inline-flex items-center gap-1">
      <span
        className={cn(
          "rounded-full border px-2 py-px text-[10px]",
          STATUS_TONE[status] ?? "border-border",
        )}
      >
        {status}
      </span>
      {active && (
        <span className="rounded-full border border-primary/40 bg-primary/15 px-2 py-px text-[10px] text-primary">
          active
        </span>
      )}
    </span>
  );
}

export function StatsLine({ stats }: { stats?: Record<string, number> | null | undefined }) {
  const entries = Object.entries(stats ?? {}).filter(([, v]) => v);
  if (!entries.length) return null;
  return (
    <p className="text-[11px] text-muted-foreground">
      {entries.map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`).join(" · ")}
    </p>
  );
}

export function FileDrop({
  onFile,
  accept = ".json,.yaml,.yml,.md,.txt,.docx,.pdf",
  busy,
  children,
}: {
  onFile: (f: File) => void;
  accept?: string;
  busy?: boolean | undefined;
  children?: ReactNode;
}) {
  const ref = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        const f = e.dataTransfer.files[0];
        if (f) onFile(f);
      }}
      className={cn(
        "flex flex-col items-center gap-2 rounded-lg border border-dashed p-5 text-center text-sm text-muted-foreground",
        over ? "border-primary bg-primary/5" : "border-border",
      )}
    >
      <input
        ref={ref}
        type="file"
        hidden
        accept={accept}
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
          e.target.value = "";
        }}
      />
      <FileJson className="h-5 w-5" />
      {children ?? <span>Drop a process document here, or</span>}
      <Button size="sm" variant="outline" disabled={busy} onClick={() => ref.current?.click()}>
        <Upload /> Choose a file
      </Button>
    </div>
  );
}

export function RefChip({ children, title }: { children: ReactNode; title?: string | undefined }) {
  return (
    <span
      title={title}
      className="inline-flex items-center rounded border border-border bg-muted/40 px-1.5 py-px font-mono text-[10px]"
    >
      {children}
    </span>
  );
}

export function ProcessUseList({
  items,
}: {
  items: Array<{ ref?: string | null; how?: string | null; target?: string | null }>;
}) {
  if (!items.length) return null;
  return (
    <ul className="space-y-0.5 text-xs">
      {items.map((u, i) => (
        <li key={i} className="flex flex-wrap items-center gap-1.5">
          {u.ref && <RefChip>{u.ref}</RefChip>}
          {u.how && <span className="text-muted-foreground">{u.how}</span>}
          {u.target && <span className="text-muted-foreground">→ {u.target}</span>}
        </li>
      ))}
    </ul>
  );
}

export function prettyJson(v: unknown): string {
  if (typeof v === "string") {
    try {
      return JSON.stringify(JSON.parse(v), null, 2);
    } catch {
      return v;
    }
  }
  return JSON.stringify(v ?? null, null, 2);
}

export interface DiffLineData {
  kind: "same" | "add" | "del";
  text: string;
}

/** A line diff by longest common subsequence (fine for documents of a few thousand lines). */
export function lineDiff(a: string, b: string): DiffLineData[] {
  const x = a.split("\n");
  const y = b.split("\n");
  const n = x.length;
  const m = y.length;
  if (n * m > 4_000_000)
    return [
      ...x.map((t) => ({ kind: "del" as const, text: t })),
      ...y.map((t) => ({ kind: "add" as const, text: t })),
    ];
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      dp[i]![j] = x[i] === y[j] ? dp[i + 1]![j + 1]! + 1 : Math.max(dp[i + 1]![j]!, dp[i]![j + 1]!);
  const out: DiffLineData[] = [];
  let i = 0,
    j = 0;
  while (i < n && j < m) {
    if (x[i] === y[j]) {
      out.push({ kind: "same", text: x[i]! });
      i++;
      j++;
    } else if (dp[i + 1]![j]! >= dp[i]![j + 1]!) out.push({ kind: "del", text: x[i++]! });
    else out.push({ kind: "add", text: y[j++]! });
  }
  while (i < n) out.push({ kind: "del", text: x[i++]! });
  while (j < m) out.push({ kind: "add", text: y[j++]! });
  return out;
}

export function DiffLine({ line }: { line: DiffLineData }) {
  return (
    <div
      className={cn(
        "px-2 whitespace-pre-wrap",
        line.kind === "add" && "bg-emerald-500/10 text-emerald-200",
        line.kind === "del" && "bg-red-500/10 text-red-200 line-through",
      )}
    >
      {line.kind === "add" ? "+ " : line.kind === "del" ? "- " : "  "}
      {line.text}
    </div>
  );
}

export function DiffView({
  before,
  after,
  className,
}: {
  before: string;
  after: string;
  className?: string | undefined;
}) {
  const lines = lineDiff(before, after);
  const changed = lines.filter((l) => l.kind !== "same").length;
  return (
    <div
      className={cn(
        "max-h-[50vh] overflow-auto rounded-md border border-border font-mono text-[11px]",
        className,
      )}
    >
      {changed === 0 ? (
        <p className="p-2 text-muted-foreground">No changes.</p>
      ) : (
        lines.map((l, i) => <DiffLine key={i} line={l} />)
      )}
    </div>
  );
}
