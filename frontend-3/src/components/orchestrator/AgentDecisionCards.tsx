/**
 * The decision cards for the agent orchestrator. Each attaches to the pipeline layer that produced
 * it in the `PipelineTimeline`, so the reasoning sits beside the decision. The named form of ids is
 * preferred, with a fall-back to bare ids for older history entries.
 */
import type { ReactNode } from "react";
import {
  Bot,
  CheckCircle2,
  ClipboardList,
  FlaskConical,
  Layers,
  ListChecks,
  ShieldCheck,
  Wrench,
  XCircle,
  type LucideIcon,
} from "lucide-react";

import {
  GuardrailView,
  LibraryProvisionedCard,
  Rationale,
  RulesSelectedCard,
} from "@/components/pipeline/DecisionCards";
import {
  ProcessAppliedCard,
  ProcessKnowledgeCard,
} from "@/components/processes/ProcessKnowledgeCards";
import { RuleOutcomeRow } from "@/components/rules/RuleOutcomeRow";
import { PrerequisitesCard } from "@/components/vault/PrerequisitesCard";
import { cn } from "@/lib/utils";
import type { RuleOutcome } from "@/types";

export interface AgentDecisionStep {
  type: string;
  data: unknown;
  at?: number | undefined;
}

/** Event type → the agent pipeline layer (backend `layers/__init__.py`) whose row shows its card. */
const AGENT_CARD_OWNER: Record<string, string> = {
  requirements: "requirement_analysis",
  prerequisites: "agent_prerequisites",
  tool_new: "capability_gap",
  process_knowledge: "knowledge_context",
  guidance: "knowledge_context",
  process_knowledge_applied: "knowledge_context",
  industry_knowledge: "industry_knowledge",
  industry_knowledge_applied: "industry_knowledge",
  archetype: "agent_archetype",
  library_provisioned: "library_provisioning",
  guardrails: "guardrail_config",
  rules_selected: "rule_selection",
  agent_config: "agent_assembly",
  rules_applied: "agent_assembly",
  agent_evaluation: "agent_evaluation",
};

export const AGENT_DECISION_EVENTS: string[] = Object.keys(AGENT_CARD_OWNER);

type Obj = Record<string, unknown>;
const o = (v: unknown): Obj => (v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const s = (v: unknown): string =>
  typeof v === "string"
    ? v
    : v == null
      ? ""
      : typeof v === "object"
        ? JSON.stringify(v)
        : String(v);
/** `{id, name}` → name; a bare id stays as it is. */
const named = (v: unknown): string =>
  v && typeof v === "object" ? s(o(v)["name"] ?? o(v)["label"] ?? o(v)["id"]) : s(v);

function Card({
  icon: Icon,
  title,
  tone,
  children,
}: {
  icon: LucideIcon;
  title: ReactNode;
  tone?: "ok" | "warn" | "bad" | undefined;
  children?: ReactNode;
}) {
  return (
    <div
      className={cn(
        "space-y-2 rounded-lg border bg-card/60 p-3 text-xs",
        tone === "ok"
          ? "border-emerald-500/30"
          : tone === "warn"
            ? "border-amber-500/40"
            : tone === "bad"
              ? "border-red-500/40"
              : "border-border",
      )}
    >
      <p className="flex items-center gap-1.5 text-sm font-medium">
        <Icon className="h-3.5 w-3.5 text-primary" /> {title}
      </p>
      {children}
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  if (children == null || children === "" || (Array.isArray(children) && !children.length))
    return null;
  return (
    <p>
      <span className="text-muted-foreground">{label}:</span> {children}
    </p>
  );
}

function Chips({ items }: { items: string[] }) {
  if (!items.length) return <span className="text-muted-foreground">none</span>;
  return (
    <span className="inline-flex flex-wrap gap-1 align-middle">
      {items.map((x, i) => (
        <span
          key={`${x}:${i}`}
          className="rounded-full border border-border bg-muted/40 px-2 py-0.5 text-[10px]"
        >
          {x}
        </span>
      ))}
    </span>
  );
}

export function RequirementsView({ data }: { data: unknown }) {
  const d = o(data);
  const criteria = arr(d["success_criteria"]).map(s);
  const risks = arr(d["risk_factors"]).map(s);
  return (
    <div className="space-y-1">
      <Field label="Intent">{s(d["intent"])}</Field>
      <Field label="Task">{s(d["task_type"])}</Field>
      <Field label="Domain">{s(d["domain"])}</Field>
      <Field label="Deliverable">{s(d["deliverable"])}</Field>
      <Field label="Complexity">{s(d["complexity"])}</Field>
      {criteria.length > 0 && (
        <div>
          <p className="text-muted-foreground">Success criteria</p>
          <ul className="ml-4 list-disc">
            {criteria.map((c, i) => (
              <li key={i}>{c}</li>
            ))}
          </ul>
        </div>
      )}
      {risks.length > 0 && <Field label="Risks">{risks.join("; ")}</Field>}
      <Rationale text={d["reasoning"]} />
    </div>
  );
}

function RequirementsCard({ data }: { data: unknown }) {
  return (
    <Card icon={ClipboardList} title="Requirements">
      <RequirementsView data={data} />
    </Card>
  );
}

export function ToolBuiltView({ data }: { data: unknown }) {
  const d = o(data);
  return (
    <p className="flex items-center gap-1.5">
      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
      <span className="font-mono">{s(d["tool_name"] ?? d["name"])}</span>
      {d["version"] != null && <span className="text-muted-foreground">v{s(d["version"])}</span>}
      <span className="text-muted-foreground">
        {s(d["status"]) === "pending_approval" ? "built — awaiting approval" : "built and approved"}
      </span>
    </p>
  );
}

function ToolBuiltCard({ data }: { data: unknown }) {
  return (
    <Card icon={Wrench} title="New capability" tone="ok">
      <ToolBuiltView data={data} />
    </Card>
  );
}

function ArchetypeCard({ data }: { data: unknown }) {
  const d = o(data);
  const conflicts = arr(d["conflicts"]).map(s);
  return (
    <Card icon={Layers} title="Agent type" tone={conflicts.length ? "warn" : undefined}>
      {arr(d["decisions"]).map((x, i) => {
        const dec = o(x);
        const patterns = arr(dec["patterns"]).map(s);
        return (
          <div key={i} className="space-y-1">
            <p>
              <b>{s(dec["name"])}</b>: {s(dec["primary_type"])}
              {patterns.length ? ` + ${patterns.join(", ")}` : ""}{" "}
              <span className="text-muted-foreground">({s(dec["source"])})</span>
            </p>
            <Rationale text={dec["rationale"]} />
          </div>
        );
      })}
      {conflicts.length > 0 && <p className="text-amber-300">Conflicts: {conflicts.join("; ")}</p>}
    </Card>
  );
}

export function AgentConfigView({ data }: { data: unknown }) {
  const d = o(data);
  const libraries = arr(d["libraries"]).length
    ? arr(d["libraries"])
    : arr(d["document_library_ids"]);
  const rationale = d["rationale"];
  return (
    <div className="space-y-1">
      <Field label="Name">
        <span className="font-mono">{s(d["agent_name"])}</span>
      </Field>
      <Field label="Description">{s(d["description"])}</Field>
      <Field label="Model">
        {s(d["model"])}
        {d["temperature"] != null ? ` · temperature ${s(d["temperature"])}` : ""}
        {d["tier"] ? ` · ${s(d["tier"])}` : ""}
      </Field>
      <Field label="Type">{named(d["archetype"])}</Field>
      <Field label="Tools">
        <Chips items={arr(d["tools"]).map(named)} />
      </Field>
      <Field label="Connectors">
        <Chips items={arr(d["connectors"]).map(named)} />
      </Field>
      <Field label="Libraries">
        <Chips items={libraries.map((l) => named(l) + (o(l)["created"] ? " (new)" : ""))} />
      </Field>
      {d["knowledge_graph"] ? <Field label="Knowledge graph">on</Field> : null}
      {d["guardrails"] ? <Field label="Guardrails">{s(d["guardrails"])}</Field> : null}
      {rationale && typeof rationale === "object" ? (
        Object.entries(o(rationale)).map(([k, v]) => (
          <div key={k}>
            <p className="text-[10px] text-muted-foreground uppercase">{k.replace(/_/g, " ")}</p>
            <Rationale text={typeof v === "string" ? v : Object.values(o(v)).map(s).join(" ")} />
          </div>
        ))
      ) : (
        <Rationale text={rationale} />
      )}
    </div>
  );
}

function AgentConfigCard({ data }: { data: unknown }) {
  return (
    <Card icon={Bot} title="Agent configuration">
      <AgentConfigView data={data} />
    </Card>
  );
}

export function AgentEvaluationView({ data }: { data: unknown }) {
  const d = o(data);
  const tests = arr(d["tests"]).map(o);
  const rebuilt = arr(d["tools_rebuilt"]).map(named);
  return (
    <div className="space-y-2">
      <p>
        {s(d["passed_after"])} of {tests.length} test{tests.length === 1 ? "" : "s"} pass
        {d["passed_first"] !== d["passed_after"] ? (
          <span className="text-muted-foreground"> (first run: {s(d["passed_first"])})</span>
        ) : null}
      </p>
      {rebuilt.length > 0 && <p className="text-muted-foreground">Rebuilt: {rebuilt.join(", ")}</p>}
      {d["instructions_revised"] ? (
        <p className="text-muted-foreground">The instructions were revised.</p>
      ) : null}
      <ul className="space-y-1.5">
        {tests.map((t, i) => (
          <li key={i} className="space-y-0.5">
            <p className="flex items-start gap-1.5">
              {t["passed"] ? (
                <CheckCircle2 className="mt-px h-3.5 w-3.5 shrink-0 text-emerald-400" />
              ) : (
                <XCircle className="mt-px h-3.5 w-3.5 shrink-0 text-red-400" />
              )}
              <span>{s(t["prompt"])}</span>
            </p>
            {t["reason"] ? <p className="ml-5 text-muted-foreground">{s(t["reason"])}</p> : null}
            {arr(t["tool_calls"]).length > 0 && (
              <p className="ml-5 text-[10px] text-muted-foreground">
                Tools called:{" "}
                {arr(t["tool_calls"])
                  .map((c) => named(o(c)["name"] ?? c))
                  .join(", ")}
              </p>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function AgentEvaluationCard({ data }: { data: unknown }) {
  const d = o(data);
  const total = arr(d["tests"]).length;
  const passed = Number(d["passed_after"] ?? 0);
  return (
    <Card
      icon={FlaskConical}
      title="Evaluation"
      tone={total && passed === total ? "ok" : total ? "warn" : undefined}
    >
      <AgentEvaluationView data={data} />
    </Card>
  );
}

function GenericCard({ type, data }: { type: string; data: unknown }) {
  const d = o(data);
  const text = s(d["summary"] ?? d["message"]);
  return (
    <Card icon={ListChecks} title={type.replace(/_/g, " ")}>
      {text ? (
        <p>{text}</p>
      ) : (
        <pre className="max-h-40 overflow-auto font-mono text-[10px] text-muted-foreground">
          {JSON.stringify(data, null, 2)}
        </pre>
      )}
    </Card>
  );
}

function renderAgentCard(step: AgentDecisionStep): ReactNode {
  const { type, data } = step;
  switch (type) {
    case "requirements":
      return <RequirementsCard data={data} />;
    case "prerequisites":
      return <PrerequisitesCard event={data} />;
    case "tool_new":
      return <ToolBuiltCard data={data} />;
    case "process_knowledge":
    case "industry_knowledge":
      return <ProcessKnowledgeCard data={data} />;
    case "process_knowledge_applied":
    case "industry_knowledge_applied":
      return <ProcessAppliedCard data={data} />;
    case "archetype":
      return <ArchetypeCard data={data} />;
    case "library_provisioned":
      return <LibraryProvisionedCard data={data} />;
    case "guardrails":
      return (
        <Card icon={ShieldCheck} title="Guardrails">
          <GuardrailView data={data} />
        </Card>
      );
    case "rules_selected":
      return <RulesSelectedCard data={data} />;
    case "rules_applied":
      return (
        <Card icon={ShieldCheck} title="Rules applied at creation">
          <RuleOutcomeRow outcomes={arr(o(data)["outcomes"]) as RuleOutcome[]} />
        </Card>
      );
    case "agent_config":
      return <AgentConfigCard data={data} />;
    case "agent_evaluation":
      return <AgentEvaluationCard data={data} />;
    default:
      return <GenericCard type={type} data={data} />;
  }
}

/** Every card of a run in order, for history recorded without a pipeline manifest. */
export function AgentDecisions({ steps }: { steps: AgentDecisionStep[] }) {
  const shown = steps.filter((x) => AGENT_CARD_OWNER[x.type]);
  if (!shown.length) return null;
  return (
    <div className="space-y-2">
      {shown.map((st, i) => (
        <div key={`${st.type}:${i}`}>{renderAgentCard(st)}</div>
      ))}
    </div>
  );
}

/** Layer name → the cards its row shows (the latest payload per event type; every new tool). */
export function agentLayerCards(steps: AgentDecisionStep[]): Record<string, ReactNode> {
  const byLayer: Record<string, Array<[string, AgentDecisionStep]>> = {};
  for (const [i, st] of steps.entries()) {
    const layer = AGENT_CARD_OWNER[st.type];
    if (!layer) continue;
    const list = (byLayer[layer] ??= []);
    const key = st.type === "tool_new" ? `tool_new:${i}` : st.type;
    const at = list.findIndex(([k]) => k === key);
    if (at >= 0) list[at] = [key, st];
    else list.push([key, st]);
  }
  const out: Record<string, ReactNode> = {};
  for (const [layer, list] of Object.entries(byLayer)) {
    out[layer] = (
      <div className="space-y-2">
        {list.map(([key, st]) => (
          <div key={key}>{renderAgentCard(st)}</div>
        ))}
      </div>
    );
  }
  return out;
}

/** Layer name → `{event type: payload}`, for the timeline's raw view. */
export function agentLayerRaw(steps: AgentDecisionStep[]): Record<string, unknown> {
  const out: Record<string, Record<string, unknown>> = {};
  for (const st of steps) {
    const layer = AGENT_CARD_OWNER[st.type];
    if (!layer) continue;
    const bucket = (out[layer] ??= {});
    if (st.type === "tool_new") ((bucket["tool_new"] ??= []) as unknown[]).push(st.data);
    else bucket[st.type] = st.data;
  }
  return out;
}
