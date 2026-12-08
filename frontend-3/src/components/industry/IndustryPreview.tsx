/**
 * The planning preview: what a plan with a given goal would be given, per decision, and what a
 * tool or activity's code would be given. View names must match the backend's planning views.
 */
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Loader2, Play } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { industryApi, type IndustryPreview } from "@/api/industry";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

import { CATEGORY, FORCE, RELATION } from "./labels";
import { NodeSelect, type TreeIndex } from "./IndustryTree";

/** Planning views in plan order. */
export const VIEW_LABEL: Record<string, string> = {
  archetype: "Archetype",
  decomposition: "Decomposition",
  design: "Design",
  topology: "Topology",
  data_flow: "Data flow",
  guardrail: "Guardrails",
  agent_identity: "Agent identity",
  agent_instructions: "Agent instructions",
  agent_tools: "Agent tools",
  agent_connectors: "Agent connectors",
  agent_libraries: "Agent libraries",
  agent_rules: "Agent rules",
  agent_guardrail: "Agent guardrail",
  revision: "Revision",
};

const FORCE_BY_LABEL: Record<string, string> = {
  MANDATORY: "must",
  PROHIBITED: "avoid",
  RECOMMENDED: "should",
  INFO: "may",
};

export function IndustryPreviewPanel({ index, enabled }: { index: TreeIndex; enabled: boolean }) {
  const [goal, setGoal] = useState("");
  const [node, setNode] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [view, setView] = useState<string | null>(null);
  const run = useMutation({
    mutationFn: () =>
      industryApi.preview({
        goal,
        ...(node ? { concept_ids: [node] } : {}),
        ...(code.trim() ? { code_text: code.trim() } : {}),
      }),
    onSuccess: (r: IndustryPreview) =>
      setView(Object.keys(VIEW_LABEL).find((v) => r.planning[v]) ?? null),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const r = run.data;
  const views = r ? Object.keys(VIEW_LABEL).filter((v) => r.planning[v]) : [];

  return (
    <div className="space-y-4">
      {!enabled && (
        <p className="rounded-md bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
          Industry knowledge is off in Settings, so builds receive none of this until it is switched
          on.
        </p>
      )}
      <div className="grid gap-3 lg:grid-cols-2">
        <div className="space-y-1.5">
          <Label>Goal</Label>
          <Textarea
            rows={3}
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            placeholder="Approve mortgage applications under the new affordability rules"
          />
        </div>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>Scope (optional — else matched from the goal)</Label>
            <NodeSelect index={index} value={node} onChange={setNode} />
          </div>
          <div className="space-y-1.5">
            <Label>Code purpose (optional)</Label>
            <Input
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="Calculate the loan-to-value ratio"
            />
          </div>
        </div>
      </div>
      <Button onClick={() => run.mutate()} disabled={run.isPending || (!goal.trim() && !node)}>
        {run.isPending ? <Loader2 className="animate-spin" /> : <Play />} Preview
      </Button>

      {r && (
        <div className="space-y-4">
          <p className="text-sm">
            Scope:{" "}
            {r.scope
              ? r.scope.scoped
                ? `${r.scope.domains.map((d) => d.label ?? d.id).join(", ")} (matched from the goal)`
                : "no domain matched the goal"
              : `${r.concept_ids.join(", ")} (chosen)`}
          </p>
          {r.pack.message && <p className="text-xs text-muted-foreground">{r.pack.message}</p>}
          <ul className="space-y-1">
            {r.pack.items.map((it) => {
              const f = FORCE[FORCE_BY_LABEL[it.force] ?? "may"]!;
              const c = it.category ? CATEGORY[it.category] : undefined;
              const rel = it.relation ? RELATION[it.relation] : undefined;
              return (
                <li
                  key={it.ref}
                  className="flex flex-wrap items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 text-sm"
                >
                  <span className={cn("rounded border px-1.5 text-[10px]", f.tone)}>{f.label}</span>
                  {c && <span className={cn("rounded px-1.5 text-[10px]", c.tone)}>{c.label}</span>}
                  <span className="min-w-0 flex-1 truncate">{it.title}</span>
                  {it.path && <span className="text-[11px] text-muted-foreground">{it.path}</span>}
                  {rel && (
                    <span className={cn("rounded px-1.5 text-[10px]", rel.tone)}>{rel.label}</span>
                  )}
                  {typeof it.score === "number" && (
                    <span className="font-mono text-[10px] text-muted-foreground">
                      {it.score.toFixed(2)}
                    </span>
                  )}
                </li>
              );
            })}
            {!r.pack.items.length && (
              <li className="text-sm text-muted-foreground">No items for this scope.</li>
            )}
          </ul>
          {views.length > 0 && (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-1">
                {views.map((v) => (
                  <button
                    key={v}
                    type="button"
                    onClick={() => setView(v)}
                    className={cn(
                      "rounded-full border px-2.5 py-0.5 text-xs",
                      view === v
                        ? "border-primary bg-primary/15 text-primary"
                        : "border-border text-muted-foreground",
                    )}
                  >
                    {VIEW_LABEL[v]}
                  </button>
                ))}
              </div>
              {view && (
                <pre className="custom-scrollbar max-h-80 overflow-auto rounded-md bg-muted/40 p-3 text-[11px] whitespace-pre-wrap">
                  {r.planning[view]}
                </pre>
              )}
            </div>
          )}
          <div className="space-y-1">
            <p className="eyebrow">What the code receives</p>
            {r.code_text ? (
              <pre className="custom-scrollbar max-h-60 overflow-auto rounded-md bg-muted/40 p-3 text-[11px] whitespace-pre-wrap">
                {r.code_text}
              </pre>
            ) : (
              <p className="text-xs text-muted-foreground">
                Nothing — no item in scope reaches generated code.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
