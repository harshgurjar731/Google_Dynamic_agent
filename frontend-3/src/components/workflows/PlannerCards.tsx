/**
 * The workflow planner's decision cards. Each payload belongs to exactly one layer and
 * `PLANNER_CARD_OWNER` attaches each card to its layer's row in the timeline. There is one
 * consolidated plan per layer, but old per-activity events are still accepted for older history.
 * When only the model service is not answering, nothing in the workflow failed, and the card
 * says so.
 */
import { useState, type ReactNode } from "react";
import { Link } from "@tanstack/react-router";
import {
  AlertTriangle,
  Bot,
  Boxes,
  CheckCircle2,
  Code2,
  FileCheck2,
  FlaskConical,
  GitBranch,
  ListChecks,
  Loader2,
  Network,
  PackageCheck,
  RotateCcw,
  Rocket,
  ShieldCheck,
  Workflow,
  XCircle,
  type LucideIcon,
} from "lucide-react";
import { toast } from "sonner";

import { workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import {
  LibraryProvisionedCard,
  Rationale,
  RulesSelectedCard,
} from "@/components/pipeline/DecisionCards";
import {
  ProcessAppliedCard,
  ProcessKnowledgeCard,
} from "@/components/processes/ProcessKnowledgeCards";
import { Button } from "@/components/ui/button";
import { PrerequisitesCard } from "@/components/vault/PrerequisitesCard";
import { BLOCK } from "@/lib/terminology";
import { stepTypeIdentity } from "@/lib/status";
import { cn } from "@/lib/utils";

export type PlannerStepType = string;

export interface PlannerStep {
  type: PlannerStepType;
  data: unknown;
  at?: number | undefined;
}

/** Event type → the layer whose row shows its card. */
export const PLANNER_CARD_OWNER: Record<string, string> = {
  capabilities: "goal_decomposition",
  process_knowledge: "knowledge_context",
  industry_knowledge: "industry_knowledge",
  process_knowledge_applied: "knowledge_context",
  industry_knowledge_applied: "industry_knowledge",
  guidance: "knowledge_context",
  data_contract: "data_contract",
  input_schema: "input_schema",
  execution_modes: "execution_mode",
  pattern_expansion: "pattern_expansion",
  reuse_plan: "capability_reuse",
  reuse: "capability_reuse",
  prerequisites: "workflow_prerequisites",
  code_prerequisites: "activity_gap",
  activity_plan: "activity_gap",
  tool_new: "activity_gap",
  tool_exists: "activity_gap",
  tool_failed: "activity_gap",
  agent_designed: "agent_design",
  agent_new: "agent_provisioning",
  agent_exists: "agent_provisioning",
  agents_failed: "agent_provisioning",
  handoffs: "agent_provisioning",
  library_provisioned: "agent_provisioning",
  agent_rules_selected: "agent_rule_selection",
  workflow_rules_selected: "workflow_rule_selection",
  topology: "step_topology",
  data_flow: "data_flow",
  database_queries: "database_query",
  oversight: "oversight_placement",
  workflow_guardrails: "workflow_guardrail",
  validation: "workflow_validation",
  workflow_ready: "workflow_persistence",
  input_library: "workflow_persistence",
  process_traceability: "workflow_persistence",
  compiled: "workflow_compilation",
  test_scenarios: "scenario_design",
  dry_run: "workflow_dry_run",
  workflow_test: "workflow_review",
  workflow_accepted: "workflow_review",
  workflow_draft: "workflow_review",
  workflow_revised: "workflow_review",
  plan_rolled_back: "workflow_review",
  registered: "workflow_registration",
};

export const PLANNER_CARD_EVENTS = new Set([
  ...Object.keys(PLANNER_CARD_OWNER),
  "plan_item_created",
  "fatal_error",
  "error",
]);

type Obj = Record<string, unknown>;
const o = (v: unknown): Obj => (v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : {});
const arr = (v: unknown): Obj[] => (Array.isArray(v) ? (v as Obj[]) : []);
const s = (v: unknown): string =>
  typeof v === "string"
    ? v
    : v == null
      ? ""
      : typeof v === "object"
        ? JSON.stringify(v)
        : String(v);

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
        tone === "ok" && "border-emerald-500/30",
        tone === "warn" && "border-amber-500/40",
        tone === "bad" && "border-red-500/40",
        !tone && "border-border",
      )}
    >
      <p className="flex items-center gap-1.5 text-sm font-medium">
        <Icon className="h-3.5 w-3.5 text-primary" /> {title}
      </p>
      {children}
    </div>
  );
}

function Chips({ items }: { items: string[] }) {
  if (!items.length) return null;
  return (
    <div className="flex flex-wrap gap-1">
      {items.map((x, i) => (
        <span
          key={`${x}:${i}`}
          className="rounded-full border border-border bg-muted/40 px-2 py-0.5 text-[10px]"
        >
          {x}
        </span>
      ))}
    </div>
  );
}

function ModelDown({ error }: { error: string }) {
  const down = /unavailable|overloaded|429|503|quota|rate.?limit|deadline/i.test(error);
  return down ? (
    <p className="text-amber-300">
      The model service is not answering right now — nothing in the workflow failed. Try again
      shortly.
    </p>
  ) : (
    <p className="text-red-300">{error}</p>
  );
}

export function CapabilitiesCard({ data }: { data: unknown }) {
  const d = o(data);
  const caps = arr(d["capabilities"] ?? data);
  return (
    <Card icon={ListChecks} title={`${caps.length} capabilit${caps.length === 1 ? "y" : "ies"}`}>
      <ol className="list-decimal space-y-1 pl-4">
        {caps.map((c, i) => (
          <li key={s(c["id"]) || i}>
            <b>{s(c["name"] ?? c["id"])}</b>
            {c["description"] ? (
              <span className="text-muted-foreground"> — {s(c["description"])}</span>
            ) : null}
            {c["mode"] ? (
              <span className="ml-1 text-[10px] text-primary">[{s(c["mode"])}]</span>
            ) : null}
          </li>
        ))}
      </ol>
      <Rationale text={d["reasoning"]} />
    </Card>
  );
}

export function ExecutionModesCard({ data }: { data: unknown }) {
  const d = o(data);
  const modes = arr(d["modes"] ?? d["capabilities"] ?? data);
  const counts: Record<string, number> = {};
  for (const m of modes) counts[s(m["mode"])] = (counts[s(m["mode"])] ?? 0) + 1;
  return (
    <Card icon={GitBranch} title="How each part runs">
      <Chips items={Object.entries(counts).map(([k, n]) => `${n} × ${k || "unknown"}`)} />
      <ul className="space-y-0.5">
        {modes.map((m, i) => (
          <li key={i}>
            {s(m["capability"] ?? m["id"] ?? m["name"])}: <b>{s(m["mode"])}</b>
            {m["reason"] ? (
              <span className="text-muted-foreground"> — {s(m["reason"])}</span>
            ) : null}
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function ReusePlanCard({ data }: { data: unknown }) {
  const d = o(data);
  const reuse = arr(d["reuse"] ?? d["items"]);
  const build = arr(d["build"]);
  return (
    <Card icon={Boxes} title="Reuse what exists">
      {reuse.length ? (
        <ul className="space-y-0.5">
          {reuse.map((r, i) => (
            <li key={i}>
              <CheckCircle2 className="mr-1 inline h-3 w-3 text-emerald-400" />
              {s(r["capability"])} → <b>{s(r["name"] ?? r["ref"])}</b>{" "}
              <span className="text-muted-foreground">({s(r["kind"])})</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-muted-foreground">Nothing existing fits; everything is built new.</p>
      )}
      {build.length > 0 && (
        <p className="text-muted-foreground">
          To build: {build.map((b) => s(b["capability"] ?? b["name"])).join(", ")}
        </p>
      )}
      <Rationale text={d["reasoning"]} />
    </Card>
  );
}

function FailedActivities({ rows, workflowName }: { rows: Obj[]; workflowName?: string }) {
  if (!rows.length) return null;
  return (
    <ul className="space-y-1">
      {rows.map((r, i) => (
        <li key={i} className="rounded-md border border-red-500/30 bg-red-500/5 p-2">
          <p className="flex items-center gap-1.5">
            <XCircle className="h-3 w-3 text-red-400" /> <b>{s(r["name"] ?? r["step_id"])}</b>
          </p>
          {r["error"] ? <ModelDown error={s(r["error"])} /> : null}
          {workflowName && r["step_id"] ? (
            <RetryBuildButton workflowName={workflowName} stepId={s(r["step_id"])} />
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export function ActivityPlanCard({ data, workflowName }: { data: unknown; workflowName?: string }) {
  const d = o(data);
  const items = arr(d["items"] ?? d["activities"] ?? d["plan"]);
  const failed = items.filter((x) => s(x["status"]) === "failed");
  const built = items.filter((x) => ["created", "new", "built"].includes(s(x["status"])));
  const reused = items.filter((x) => ["exists", "reused"].includes(s(x["status"])));
  const ActIcon = BLOCK.activity.icon;
  return (
    <Card
      icon={ActIcon}
      title={`${BLOCK.activity.plural}: ${built.length} built · ${reused.length} reused${failed.length ? ` · ${failed.length} failed` : ""}`}
      tone={failed.length ? "warn" : undefined}
    >
      <ul className="space-y-0.5">
        {items
          .filter((x) => s(x["status"]) !== "failed")
          .map((x, i) => (
            <li key={i}>
              <span className={cn("mr-1 rounded px-1 text-[10px]", BLOCK.activity.chip)}>
                {s(x["status"]) || "planned"}
              </span>
              <b className="font-mono">{s(x["name"])}</b>
              {x["purpose"] ? (
                <span className="text-muted-foreground"> — {s(x["purpose"])}</span>
              ) : null}
            </li>
          ))}
      </ul>
      <FailedActivities rows={failed} {...(workflowName ? { workflowName } : {})} />
    </Card>
  );
}

export function AgentDesignedCard({ data }: { data: unknown }) {
  const d = o(data);
  const agents = arr(d["agents"] ?? data);
  return (
    <Card icon={Bot} title={`${agents.length} agent${agents.length === 1 ? "" : "s"} designed`}>
      <ul className="space-y-1.5">
        {agents.map((a, i) => (
          <AgentRecordCard key={i} data={a} />
        ))}
      </ul>
    </Card>
  );
}

export function AgentRecordCard({ data }: { data: unknown }) {
  const a = o(data);
  const tools = (Array.isArray(a["tools"]) ? a["tools"] : []) as unknown[];
  return (
    <li className="rounded-md border border-border p-2">
      <p className="flex items-center gap-1.5">
        <Bot className="h-3 w-3 text-purple-400" /> <b>{s(a["name"])}</b>
        {a["model"] ? (
          <span className="font-mono text-[10px] text-muted-foreground">{s(a["model"])}</span>
        ) : null}
        {a["agent_id"] || a["id"] ? (
          <Link
            to="/agents/$id"
            params={{ id: s(a["agent_id"] ?? a["id"]) }}
            className="ml-auto text-[10px] text-primary hover:underline"
          >
            open
          </Link>
        ) : null}
      </p>
      {a["role"] || a["description"] ? (
        <p className="text-muted-foreground">{s(a["role"] ?? a["description"])}</p>
      ) : null}
      <Chips items={tools.map((t) => (typeof t === "string" ? t : s(o(t)["name"])))} />
    </li>
  );
}

export function TopologyCard({ data }: { data: unknown }) {
  const d = o(data);
  const steps = arr(d["steps"]);
  const byType: Record<string, number> = {};
  for (const st of steps) byType[s(st["type"])] = (byType[s(st["type"])] ?? 0) + 1;
  return (
    <Card icon={Network} title={`${steps.length} steps`}>
      <Chips
        items={Object.entries(byType).map(([t, n]) => `${n} × ${stepTypeIdentity(t).label}`)}
      />
      <ol className="space-y-0.5">
        {steps.map((st, i) => (
          <li key={i} className="font-mono">
            {s(st["id"])}
            {Array.isArray(st["next_steps"]) && (st["next_steps"] as unknown[]).length ? (
              <span className="text-muted-foreground">
                {" "}
                → {(st["next_steps"] as string[]).join(", ")}
              </span>
            ) : null}
          </li>
        ))}
      </ol>
      <Rationale text={d["reasoning"]} />
    </Card>
  );
}

export function DataFlowCard({ data }: { data: unknown }) {
  const d = o(data);
  const links = arr(d["links"] ?? d["bindings"] ?? d["edges"]);
  return (
    <Card icon={Workflow} title="Data flow">
      {links.length ? (
        <ul className="space-y-0.5 font-mono text-[11px]">
          {links.map((l, i) => (
            <li key={i}>
              {s(l["from"] ?? l["source"])} → {s(l["to"] ?? l["target"])}
              {l["field"] ? (
                <span className="text-muted-foreground"> ({s(l["field"])})</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-muted-foreground">
          {s(d["summary"]) || "Each step reads the previous step's output."}
        </p>
      )}
    </Card>
  );
}

export function InputSchemaCard({ data }: { data: unknown }) {
  const d = o(data);
  const fields = arr(d["fields"] ?? d["input_schema"] ?? data);
  return (
    <Card icon={FileCheck2} title={`${fields.length} input${fields.length === 1 ? "" : "s"}`}>
      <ul className="space-y-0.5">
        {fields.map((f, i) => (
          <li key={i}>
            <b className="font-mono">{s(f["name"])}</b>{" "}
            <span className="text-muted-foreground">{s(f["type"])}</span>
            {f["required"] === false ? (
              <span className="text-muted-foreground"> · optional</span>
            ) : null}
            {f["description"] ? (
              <span className="text-muted-foreground"> — {s(f["description"])}</span>
            ) : null}
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function WorkflowGuardrailCard({ data }: { data: unknown }) {
  const d = o(data);
  return (
    <Card icon={ShieldCheck} title="Workflow guardrails">
      <p>{s(d["summary"]) || "Guardrails applied."}</p>
      <Rationale text={d["reasoning"]} />
    </Card>
  );
}

export function ValidationCard({ data }: { data: unknown }) {
  const d = o(data);
  const issues = arr(d["issues"]);
  const errors = issues.filter((i) => s(i["severity"]) === "error");
  return (
    <Card
      icon={ListChecks}
      title={errors.length ? `${errors.length} problem(s)` : "Valid"}
      tone={errors.length ? "warn" : "ok"}
    >
      {issues.length > 0 && (
        <ul className="space-y-0.5">
          {issues.slice(0, 20).map((i, k) => (
            <li
              key={k}
              className={s(i["severity"]) === "error" ? "text-red-300" : "text-amber-300"}
            >
              {i["step_id"] ? <span className="font-mono">{s(i["step_id"])}: </span> : null}
              {s(i["message"])}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function ToolRowCard({ data }: { data: unknown }) {
  const d = o(data);
  return (
    <li className="flex items-center gap-1.5">
      <BLOCK.activity.icon className="h-3 w-3 text-pink-400" />{" "}
      <b className="font-mono">{s(d["name"])}</b>
      <span className="text-muted-foreground">{s(d["status"] ?? d["state"])}</span>
    </li>
  );
}

export function WorkflowReadyCard({ data }: { data: unknown }) {
  const d = o(data);
  const name = s(d["workflow_name"] ?? d["name"]);
  return (
    <Card icon={Workflow} title="Workflow saved" tone="ok">
      <p>
        <Link
          to="/workflows/$workflowName"
          params={{ workflowName: name }}
          className="font-mono text-primary hover:underline"
        >
          {name}
        </Link>
        {d["step_count"] ? ` · ${s(d["step_count"])} steps` : ""}
      </p>
    </Card>
  );
}

export function CompiledCard({ data }: { data: unknown }) {
  const d = o(data);
  return (
    <Card icon={Code2} title="Compiled" tone="ok">
      <p className="text-muted-foreground">
        {d["line_count"]
          ? `${s(d["line_count"])} lines of workflow code`
          : "Workflow code generated."}
      </p>
    </Card>
  );
}

export function RegisteredCard({ data }: { data: unknown }) {
  const d = o(data);
  const ok = d["registered"] !== false && !d["error"];
  return (
    <Card
      icon={Rocket}
      title={ok ? "Registered with the worker" : "Not registered yet"}
      tone={ok ? "ok" : "warn"}
    >
      {d["error"] ? (
        <ModelDown error={s(d["error"])} />
      ) : (
        <p className="text-muted-foreground">{s(d["message"]) || "Ready to run."}</p>
      )}
    </Card>
  );
}

export function buildLedger(steps: PlannerStep[]): Obj[] {
  return steps.filter((x) => x.type === "plan_item_created").map((x) => o(x.data));
}

export function BuildLedgerCard({ steps }: { steps: PlannerStep[] }) {
  const items = buildLedger(steps);
  if (!items.length) return null;
  return (
    <Card icon={PackageCheck} title={`Created by this plan (${items.length})`}>
      <ul className="space-y-0.5">
        {items.map((it, i) => (
          <li key={i}>
            <span className="text-muted-foreground">{s(it["kind"])}</span> <b>{s(it["name"])}</b>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export interface ScenarioRow {
  name: string;
  input?: unknown;
  expect?: unknown;
}

export function ScenariosCard({ data }: { data: unknown }) {
  const d = o(data);
  const sc = arr(d["scenarios"] ?? data);
  return (
    <Card icon={FlaskConical} title={`${sc.length} test scenario${sc.length === 1 ? "" : "s"}`}>
      <ul className="space-y-0.5">
        {sc.map((x, i) => (
          <li key={i}>
            <b>{s(x["name"] ?? x["id"])}</b>
            {x["description"] ? (
              <span className="text-muted-foreground"> — {s(x["description"])}</span>
            ) : null}
          </li>
        ))}
      </ul>
    </Card>
  );
}

export interface DryRunResult {
  passed?: boolean;
  results?: Obj[];
}

export function DryRunCard({ data }: { data: unknown }) {
  const d = o(data);
  const results = arr(d["results"] ?? d["scenarios"]);
  const failed = results.filter((r) => r["passed"] === false || s(r["status"]) === "failed");
  return (
    <Card
      icon={FlaskConical}
      title={
        failed.length
          ? `${failed.length} of ${results.length} scenarios failed`
          : `${results.length} scenarios passed`
      }
      tone={failed.length ? "warn" : "ok"}
    >
      <ul className="space-y-0.5">
        {results.map((r, i) => {
          const ok = !(r["passed"] === false || s(r["status"]) === "failed");
          return (
            <li key={i} className="flex items-start gap-1.5">
              {ok ? (
                <CheckCircle2 className="mt-px h-3 w-3 text-emerald-400" />
              ) : (
                <XCircle className="mt-px h-3 w-3 text-red-400" />
              )}
              <span>
                {s(r["name"] ?? r["scenario"])}
                {!ok && r["error"] ? (
                  <span className="text-red-300"> — {s(r["error"])}</span>
                ) : null}
              </span>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}

export function RollbackReportCard({ data }: { data: unknown }) {
  const d = o(data);
  const removed = arr(d["removed"] ?? d["items"]);
  const kept = arr(d["kept"] ?? d["failed"]);
  return (
    <Card icon={RotateCcw} title="Rolled back" tone="warn">
      <p>
        {removed.length} item(s) removed{kept.length ? `; ${kept.length} could not be removed` : ""}
        .
      </p>
      {kept.length > 0 && (
        <p className="text-amber-300">{kept.map((k) => s(k["name"] ?? k["ref"])).join(", ")}</p>
      )}
    </Card>
  );
}

export function RetryBuildButton({
  workflowName,
  stepId,
}: {
  workflowName: string;
  stepId: string;
}) {
  const [busy, setBusy] = useState(false);
  const retry = async () => {
    setBusy(true);
    try {
      const r = await workflowsApi.rebuildActivity(workflowName, stepId);
      if (
        (r as { ok?: boolean; status?: string }).ok === false ||
        (r as { status?: string }).status === "failed"
      )
        toast.error(`Activity for '${stepId}' could not be built`);
      else toast.success(`Activity for '${stepId}' rebuilt`);
    } catch (e) {
      toast.error(`Activity for '${stepId}' could not be built: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Button
      size="xs"
      variant="outline"
      onClick={() => void retry()}
      disabled={busy}
      className="mt-1"
    >
      {busy ? <Loader2 className="animate-spin" /> : <RotateCcw />} Retry build
    </Button>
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

export function renderPlannerCard(
  step: PlannerStep,
  ctx: { workflowName?: string } = {},
): ReactNode {
  const { type, data } = step;
  switch (type) {
    case "capabilities":
      return <CapabilitiesCard data={data} />;
    case "process_knowledge":
    case "industry_knowledge":
      return <ProcessKnowledgeCard data={data} />;
    case "process_knowledge_applied":
    case "industry_knowledge_applied":
      return <ProcessAppliedCard data={data} />;
    case "execution_modes":
      return <ExecutionModesCard data={data} />;
    case "reuse_plan":
    case "reuse":
      return <ReusePlanCard data={data} />;
    case "prerequisites":
    case "code_prerequisites":
      return <PrerequisitesCard event={data} />;
    case "activity_plan":
      return <ActivityPlanCard data={data} {...ctx} />;
    case "tool_new":
    case "tool_exists":
    case "tool_failed":
      return (
        <ul>
          <ToolRowCard data={{ ...o(data), status: type.replace("tool_", "") }} />
        </ul>
      );
    case "agent_designed":
      return <AgentDesignedCard data={data} />;
    case "agent_new":
    case "agent_exists":
      return (
        <ul>
          <AgentRecordCard data={data} />
        </ul>
      );
    case "agents_failed":
      return (
        <Card icon={AlertTriangle} title="Agents not created" tone="bad">
          {arr(o(data)["failures"] ?? data).map((f, i) => (
            <ModelDown key={i} error={`${s(f["name"])}: ${s(f["error"])}`} />
          ))}
        </Card>
      );
    case "library_provisioned":
      return <LibraryProvisionedCard data={data} />;
    case "agent_rules_selected":
    case "workflow_rules_selected":
      return <RulesSelectedCard data={data} />;
    case "topology":
      return <TopologyCard data={data} />;
    case "data_flow":
      return <DataFlowCard data={data} />;
    case "input_schema":
      return <InputSchemaCard data={data} />;
    case "workflow_guardrails":
      return <WorkflowGuardrailCard data={data} />;
    case "validation":
      return <ValidationCard data={data} />;
    case "workflow_ready":
      return <WorkflowReadyCard data={data} />;
    case "compiled":
      return <CompiledCard data={data} />;
    case "registered":
      return <RegisteredCard data={data} />;
    case "test_scenarios":
      return <ScenariosCard data={data} />;
    case "dry_run":
    case "workflow_test":
      return <DryRunCard data={data} />;
    case "plan_rolled_back":
      return <RollbackReportCard data={data} />;
    case "fatal_error":
    case "error":
      return (
        <Card icon={AlertTriangle} title="Planning stopped" tone="bad">
          <ModelDown error={s(o(data)["message"] ?? o(data)["error"] ?? data)} />
        </Card>
      );
    default:
      return <GenericCard type={type} data={data} />;
  }
}

/** Layer name → the cards its row shows (the latest payload per event type). */
export function plannerLayerCards(
  steps: PlannerStep[],
  ctx: { workflowName?: string } = {},
): Record<string, ReactNode> {
  const byLayer: Record<string, Map<string, PlannerStep>> = {};
  for (const st of steps) {
    const layer = PLANNER_CARD_OWNER[st.type];
    if (!layer) continue;
    (byLayer[layer] ??= new Map()).set(st.type, st);
  }
  const out: Record<string, ReactNode> = {};
  for (const [layer, m] of Object.entries(byLayer)) {
    out[layer] = (
      <div className="space-y-2">
        {[...m.values()].map((st) => (
          <div key={st.type}>{renderPlannerCard(st, ctx)}</div>
        ))}
      </div>
    );
  }
  if (steps.some((x) => x.type === "plan_item_created")) {
    const prev = out["workflow_review"];
    out["workflow_review"] = (
      <div className="space-y-2">
        {prev}
        <BuildLedgerCard steps={steps} />
      </div>
    );
  }
  return out;
}

export function plannerLayerRaw(steps: PlannerStep[]): Record<string, unknown> {
  const out: Record<string, Record<string, unknown>> = {};
  for (const st of steps) {
    const layer = PLANNER_CARD_OWNER[st.type];
    if (!layer) continue;
    (out[layer] ??= {})[st.type] = st.data;
  }
  return out;
}

/** Whatever no layer owns (errors, and history recorded without a manifest). */
export function LegacyPlannerTimeline({
  steps,
  hasManifest,
}: {
  steps: PlannerStep[];
  hasManifest: boolean;
}) {
  const shown = steps.filter((x) =>
    hasManifest
      ? !PLANNER_CARD_OWNER[x.type] &&
        PLANNER_CARD_EVENTS.has(x.type) &&
        x.type !== "plan_item_created"
      : PLANNER_CARD_EVENTS.has(x.type),
  );
  if (!shown.length) return null;
  return (
    <div className="space-y-2">
      {shown.map((st, i) => (
        <div key={`${st.type}:${i}`}>{renderPlannerCard(st)}</div>
      ))}
    </div>
  );
}
