/**
 * Two rehearsals of the planner's own machinery: what a goal narrows the ontology down to (scope),
 * and how a resource description gets classified.
 */
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Loader2, Sparkles } from "lucide-react";

import { ontologyApi } from "@/api";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { SectionCard } from "@/components/shared/SectionCard";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

import { GraphCanvas } from "./GraphCanvas";
import { toSimple } from "./OverviewTab";

interface ScopeInfo {
  label?: string;
  scoped?: boolean;
  domains?: Array<{ id: string; label?: string }>;
  scores?: Array<{ id: string; label?: string; score: number }>;
  processes?: Array<{ id?: string; label?: string; score?: number }>;
  process_threshold?: number;
}

function ConceptRow({
  label,
  id,
  score,
}: {
  label?: string | undefined;
  id: string;
  score?: number | undefined;
}) {
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="truncate">{label ?? id}</span>
      <span className="truncate font-mono text-[11px] text-muted-foreground">{id}</span>
      {score !== undefined && (
        <span className="ml-auto flex items-center gap-1.5">
          <span className="h-1.5 w-20 overflow-hidden rounded bg-muted">
            <span
              className="block h-full bg-primary"
              style={{ width: `${Math.min(100, score * 100)}%` }}
            />
          </span>
          <span className="w-10 text-right text-xs tabular-nums">{score.toFixed(2)}</span>
        </span>
      )}
    </div>
  );
}

function ScopedGraph({ goal }: { goal: string }) {
  const g = useQuery({
    queryKey: QK.scopeGraph(goal),
    queryFn: () => ontologyApi.scopeGraph(goal),
    enabled: !!goal,
  });
  if (!goal) return null;
  if (g.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  if (!g.data?.scoped)
    return <p className="text-xs text-muted-foreground">The goal did not narrow to any domain.</p>;
  const s = toSimple(g.data);
  return (
    <div className="h-[420px]">
      <GraphCanvas nodes={s.nodes} edges={s.edges} layout="hierarchy" />
    </div>
  );
}

function ScopePanel() {
  const [draft, setDraft] = useState("");
  const [goal, setGoal] = useState("");
  const scope = useQuery({
    queryKey: QK.scope(goal),
    queryFn: () => ontologyApi.scope(goal) as Promise<ScopeInfo>,
    enabled: !!goal,
  });
  return (
    <SectionCard
      title="Scope"
      description="What a goal narrows the ontology down to before planning."
    >
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setGoal(draft.trim());
        }}
      >
        <Input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="Approve supplier invoices under €10k"
        />
        <Button type="submit" disabled={!draft.trim()}>
          Scope
        </Button>
      </form>
      {scope.isLoading && <Loader2 className="mt-3 h-4 w-4 animate-spin" />}
      {scope.error && <p className="mt-3 text-sm text-red-400">{errorMessage(scope.error)}</p>}
      {scope.data && (
        <div className="mt-3 space-y-3">
          <p className="text-sm">
            <span className="text-muted-foreground">Scope:</span>{" "}
            {scope.data.label || (scope.data.scoped ? "scoped" : "unscoped")}
          </p>
          <div className="space-y-1">
            <p className="text-xs font-semibold text-muted-foreground uppercase">Domain scores</p>
            {(scope.data.scores ?? []).map((c) => (
              <ConceptRow key={c.id} id={c.id} label={c.label} score={c.score} />
            ))}
          </div>
          {!!scope.data.processes?.length && (
            <div className="space-y-1">
              <p className="text-xs font-semibold text-muted-foreground uppercase">
                Process candidates (threshold {scope.data.process_threshold ?? "—"})
              </p>
              {scope.data.processes.map((p, i) => (
                <ConceptRow key={p.id ?? i} id={p.id ?? "?"} label={p.label} score={p.score} />
              ))}
            </div>
          )}
          <ScopedGraph goal={goal} />
        </div>
      )}
    </SectionCard>
  );
}

function ClassifyPanel() {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [kind, setKind] = useState("agent");
  const run = useMutation({
    mutationFn: () => ontologyApi.classify({ name, description, subject_kind: kind }),
  });
  return (
    <SectionCard
      title="Classify"
      description="How a resource description gets classified against the vocabulary."
    >
      <div className="space-y-2">
        <div className="flex gap-2">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" />
          <select
            className="h-9 rounded-md border border-input bg-background px-2 text-sm"
            value={kind}
            onChange={(e) => setKind(e.target.value)}
          >
            {["agent", "tool", "workflow", "connector", "library"].map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
        </div>
        <Textarea
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="What it does"
          rows={3}
        />
        <Button onClick={() => run.mutate()} disabled={!name.trim() || run.isPending}>
          {run.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />} Classify
        </Button>
      </div>
      {run.error && <p className="mt-3 text-sm text-red-400">{errorMessage(run.error)}</p>}
      {run.data && (
        <div className="mt-3 space-y-2 text-sm">
          {!run.data.classified ? (
            <p className="text-muted-foreground">{run.data.detail}</p>
          ) : (
            Object.entries((run.data.result as unknown as Record<string, unknown>) ?? {}).map(
              ([k, v]) => (
                <div key={k} className="flex gap-2">
                  <span className="w-36 shrink-0 font-mono text-xs text-muted-foreground">{k}</span>
                  <span className="text-xs break-words">
                    {Array.isArray(v)
                      ? v.join(", ")
                      : typeof v === "object"
                        ? JSON.stringify(v)
                        : String(v)}
                  </span>
                </div>
              ),
            )
          )}
        </div>
      )}
    </SectionCard>
  );
}

export function ScopeTab() {
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <ScopePanel />
      <ClassifyPanel />
    </div>
  );
}
