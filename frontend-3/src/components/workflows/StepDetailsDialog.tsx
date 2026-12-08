/**
 * A read-only view of one step: what it runs, how it is configured and how it connects. Agent
 * steps also load the agent, so instructions, sampling, libraries and guardrails are visible
 * without leaving the workflow.
 */
import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowRight, Loader2 } from "lucide-react";

import { agentsApi } from "@/api/agents";
import { librariesApi } from "@/api";
import { summarizeStep, useStepCatalog } from "@/components/graph/stepSummary";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { stepTypeIdentity } from "@/lib/status";
import { cn } from "@/lib/utils";
import type { ValidationIssue, WorkflowDefinition, WorkflowStep } from "@/types";

import { IssueList } from "./ValidationPanel";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-1.5">
      <h4 className="eyebrow">{title}</h4>
      {children}
    </section>
  );
}

function Facts({ rows }: { rows: Array<[string, ReactNode]> }) {
  const shown = rows.filter(([, v]) => v !== null && v !== undefined && v !== "");
  if (!shown.length) return null;
  return (
    <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1 text-xs">
      {shown.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="min-w-0 break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

const Mono = ({ children }: { children: ReactNode }) => (
  <span className="font-mono">{children}</span>
);

function TextBlock({ text }: { text: string }) {
  return (
    <pre className="custom-scrollbar max-h-60 overflow-auto rounded-md bg-muted/40 p-2 text-[11px] whitespace-pre-wrap">
      {text}
    </pre>
  );
}

function JsonBlock({ value }: { value: unknown }) {
  return <TextBlock text={JSON.stringify(value, null, 2)} />;
}

function ChipGroup({ items }: { items: string[] }) {
  if (!items.length) return <span className="text-muted-foreground">none</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {items.map((x) => (
        <span
          key={x}
          className="rounded-full border border-border bg-muted/40 px-1.5 py-px text-[10px]"
        >
          {x}
        </span>
      ))}
    </span>
  );
}

function ParamsTable({ params }: { params: Record<string, unknown> }) {
  const rows = Object.entries(params);
  if (!rows.length) return null;
  return (
    <table className="w-full text-xs">
      <tbody>
        {rows.map(([k, v]) => (
          <tr key={k} className="border-t border-border first:border-0">
            <td className="py-1 pr-3 align-top font-mono text-muted-foreground">{k}</td>
            <td className="py-1 font-mono break-all">
              {typeof v === "string" ? v : JSON.stringify(v)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function AgentSection({ agentId }: { agentId: string }) {
  const { data: agent, isLoading } = useQuery({
    queryKey: ["agents", agentId],
    queryFn: () => agentsApi.get(agentId),
  });
  const { data: libs } = useQuery({
    queryKey: ["libraries"],
    queryFn: librariesApi.list,
    enabled: !!agent?.document_library_ids?.length,
  });
  if (isLoading)
    return (
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Loader2 className="h-3 w-3 animate-spin" /> Loading the agent…
      </p>
    );
  if (!agent)
    return <p className="text-xs text-amber-400">The agent {agentId} no longer exists.</p>;
  const libNames = (agent.document_library_ids ?? []).map(
    (id) => libs?.find((l) => l.id === id)?.name ?? id,
  );
  const tools = (agent.tools ?? []).map((t) =>
    typeof t === "string"
      ? t
      : String((t as { name?: unknown }).name ?? (t as { type?: unknown }).type ?? "tool"),
  );
  return (
    <Section title="Agent">
      <Facts
        rows={[
          [
            "Name",
            <Link
              key="a"
              to="/agents/$id"
              params={{ id: agent.id }}
              className="text-primary hover:underline"
            >
              {agent.name}
            </Link>,
          ],
          ["Model", <Mono key="m">{agent.model}</Mono>],
          ["Temperature", agent.temperature ?? "model default"],
          ["Top P", agent.top_p ?? "model default"],
          ["Max tokens", agent.max_tokens ?? "model default"],
          ["Tools", <ChipGroup key="t" items={tools} />],
          ["Libraries", <ChipGroup key="l" items={libNames} />],
          ["Guardrails", agent.guardrails?.length ? "moderation on" : "none"],
        ]}
      />
      {agent.instructions && <TextBlock text={agent.instructions} />}
    </Section>
  );
}

function BranchCard({ step }: { step: WorkflowStep }) {
  const c = step.config;
  return (
    <div className="space-y-1 rounded-lg border border-amber-500/30 bg-amber-500/5 p-2 text-xs">
      <p className="font-mono">if {String(c["expression"] ?? "?")}</p>
      <p>
        then → <Mono>{String(c["true_step"] ?? "—")}</Mono>
      </p>
      <p>
        else → <Mono>{String(c["false_step"] ?? "—")}</Mono>
      </p>
    </div>
  );
}

function StepLinks({ step, definition }: { step: WorkflowStep; definition: WorkflowDefinition }) {
  const incoming = definition.steps.filter(
    (s) =>
      s.next_steps?.includes(step.id) ||
      s.config?.["true_step"] === step.id ||
      s.config?.["false_step"] === step.id,
  );
  return (
    <Facts
      rows={[
        ["Entry step", definition.entry_step === step.id ? "yes" : ""],
        [
          "Comes after",
          incoming.length ? <ChipGroup key="in" items={incoming.map((s) => s.id)} /> : "start",
        ],
        [
          "Leads to",
          step.next_steps?.length ? (
            <span key="out" className="flex items-center gap-1">
              <ArrowRight className="h-3 w-3" /> <ChipGroup items={step.next_steps} />
            </span>
          ) : (
            "end"
          ),
        ],
        ["Parallel group", step.parallel_group ?? ""],
      ]}
    />
  );
}

export function StepDetailsBody({
  step,
  definition,
  issues = [],
}: {
  step: WorkflowStep;
  definition: WorkflowDefinition;
  issues?: ValidationIssue[];
}) {
  const catalog = useStepCatalog();
  const summary = summarizeStep(step, catalog);
  const c = step.config ?? {};
  const known = new Set([
    "agent_id",
    "agent_name",
    "tool_name",
    "arguments",
    "query_template",
    "output_schema",
    "expression",
    "true_step",
    "false_step",
    "transform_code",
    "instructions",
  ]);
  const other = Object.fromEntries(Object.entries(c).filter(([k]) => !known.has(k)));
  return (
    <div className="space-y-4">
      {step.description && <p className="text-sm text-muted-foreground">{step.description}</p>}
      {issues.length > 0 && (
        <Section title="Problems">
          <IssueList issues={issues} />
        </Section>
      )}
      {step.type === "agent" && typeof c["agent_id"] === "string" && (
        <AgentSection agentId={c["agent_id"]} />
      )}
      {step.type === "agent" && typeof c["query_template"] === "string" && (
        <Section title="What it is asked">
          <TextBlock text={c["query_template"]} />
        </Section>
      )}
      {step.type === "tool" && (
        <Section title="Activity">
          <Facts rows={summary.facts.map((f) => [f.label, f.value] as [string, ReactNode])} />
          {c["arguments"] && typeof c["arguments"] === "object" ? (
            <ParamsTable params={c["arguments"] as Record<string, unknown>} />
          ) : null}
        </Section>
      )}
      {step.type === "condition" && <BranchCard step={step} />}
      {step.type === "transform" && typeof c["transform_code"] === "string" && (
        <Section title="Transform">
          <TextBlock text={c["transform_code"]} />
        </Section>
      )}
      {c["output_schema"] ? (
        <Section title="Output schema">
          <JsonBlock value={c["output_schema"]} />
        </Section>
      ) : null}
      <Section title="Links">
        <StepLinks step={step} definition={definition} />
      </Section>
      {Object.keys(other).length > 0 && (
        <Section title="Other settings">
          <ParamsTable params={other} />
        </Section>
      )}
    </div>
  );
}

export function StepDetailsDialog({
  step,
  definition,
  issues,
  onOpenChange,
}: {
  step: WorkflowStep | null;
  definition: WorkflowDefinition;
  issues?: ValidationIssue[];
  onOpenChange: (open: boolean) => void;
}) {
  const id = step ? stepTypeIdentity(step.type) : null;
  return (
    <Dialog open={!!step} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] max-w-2xl overflow-y-auto">
        {step && id && (
          <>
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                <span
                  className={cn(
                    "rounded-md border px-1.5 py-0.5 text-[10px] uppercase",
                    id.className,
                  )}
                >
                  {id.label}
                </span>
                <span className="font-mono">{step.id}</span>
              </DialogTitle>
              <DialogDescription>Read-only view of this step.</DialogDescription>
            </DialogHeader>
            <StepDetailsBody
              step={step}
              definition={definition}
              issues={(issues ?? []).filter((i) => i.step_id === step.id)}
            />
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
