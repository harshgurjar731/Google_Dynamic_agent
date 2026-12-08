/**
 * The decision cards shared by the agent orchestrator and the workflow planner. Each renders the
 * evidence one layer produced, attached to its row in the timeline. Payloads are read defensively:
 * older history may lack fields.
 */
import type { ReactNode } from "react";
import { BookOpen, CheckCircle2, Shield, ShieldCheck, XCircle } from "lucide-react";

import { PROVIDER } from "@/lib/provider";
import { cn } from "@/lib/utils";

type Obj = Record<string, unknown>;
const o = (v: unknown): Obj => (v && typeof v === "object" ? (v as Obj) : {});
const s = (v: unknown): string => (typeof v === "string" ? v : v == null ? "" : String(v));

export function Rationale({ text, className }: { text?: unknown; className?: string | undefined }) {
  const t = s(text).trim();
  if (!t) return null;
  return (
    <p
      className={cn(
        "rounded-md border-l-2 border-primary/40 bg-muted/30 px-2.5 py-1.5 text-xs text-muted-foreground italic",
        className,
      )}
    >
      {t}
    </p>
  );
}

function CardShell({
  icon: Icon,
  title,
  children,
  tone,
}: {
  icon: typeof Shield;
  title: ReactNode;
  children: ReactNode;
  tone?: "warn" | "ok";
}) {
  return (
    <div
      className={cn(
        "space-y-2 rounded-lg border bg-card/60 p-3 text-xs",
        tone === "warn"
          ? "border-amber-500/40"
          : tone === "ok"
            ? "border-emerald-500/30"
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

/** Threshold → band: lower thresholds block more. */
export function bandFor(threshold: number | null | undefined): {
  label: string;
  className: string;
} {
  if (threshold == null) return { label: "default", className: "bg-muted text-muted-foreground" };
  if (threshold <= 0.3) return { label: "strict", className: "bg-red-500/15 text-red-300" };
  if (threshold <= 0.6) return { label: "balanced", className: "bg-amber-500/15 text-amber-300" };
  return { label: "lenient", className: "bg-emerald-500/15 text-emerald-300" };
}

export function GuardrailView({ data }: { data: unknown }) {
  const d = o(data);
  const moderation = o(
    d["moderation"] ??
      o(d["guardrails"])["moderation_llm_v2"] ??
      o(d["guardrails"])["moderation_llm_v1"],
  );
  const thresholds = o(moderation["custom_category_thresholds"] ?? d["thresholds"]);
  const entries = Object.entries(thresholds).filter(([, v]) => typeof v === "number") as Array<
    [string, number]
  >;
  return (
    <div className="space-y-2">
      {d["summary"] ? <p>{s(d["summary"])}</p> : null}
      {d["max_tool_rounds"] != null && (
        <p className="text-muted-foreground">
          Up to {s(d["max_tool_rounds"])} tool rounds per answer.
        </p>
      )}
      {entries.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {entries.map(([k, v]) => {
            const b = bandFor(v);
            return (
              <span
                key={k}
                className={cn("rounded px-1.5 py-0.5 text-[10px]", b.className)}
                title={`threshold ${v}`}
              >
                {k.replace(/_/g, " ")} · {b.label}
              </span>
            );
          })}
        </div>
      )}
      <Rationale text={d["reasoning"] ?? d["rationale"]} />
    </div>
  );
}

export function ModerationGuardrailCard({ data }: { data: unknown }) {
  return (
    <CardShell icon={ShieldCheck} title={`Safety Guardrails (${PROVIDER.moderation})`}>
      <GuardrailView data={data} />
      <p className="text-[11px] text-muted-foreground">
        Enforced by the platform's moderation outside the model — the agent cannot talk its way past
        it.
      </p>
    </CardShell>
  );
}

export function LibraryProvisionedView({ data }: { data: unknown }) {
  const d = o(data);
  if (d["error"])
    return (
      <p className="text-red-400">
        Could not create the library “{s(d["name"])}”: {s(d["error"])}
      </p>
    );
  return (
    <p>
      {d["created"] ? "Created" : "Using"} the {PROVIDER.library} <b>{s(d["name"])}</b>
      {d["capability"] ? <> for {s(d["capability"])}</> : null}
      {d["empty"] ? " — it is empty until you add documents." : "."}
    </p>
  );
}

export function LibraryProvisionedCard({ data }: { data: unknown }) {
  const items = Array.isArray(data) ? data : [data];
  return (
    <CardShell icon={BookOpen} title="Knowledge library">
      {items.map((d, i) => (
        <LibraryProvisionedView key={i} data={d} />
      ))}
    </CardShell>
  );
}

function RulePills({ rules }: { rules: Obj[] }) {
  return (
    <div className="flex flex-wrap gap-1">
      {rules.map((r, i) => (
        <span
          key={s(r["rule_id"] ?? r["id"]) || i}
          className="rounded-full border border-border bg-muted/40 px-2 py-0.5 text-[10px]"
          title={s(r["reason"])}
        >
          {s(r["name"] ?? r["rule_id"] ?? r["id"])}
          {r["applied_by"] ? (
            <span className="ml-1 text-muted-foreground">
              · {s(r["applied_by"]).replace("_", " ")}
            </span>
          ) : null}
        </span>
      ))}
    </div>
  );
}

export function RulesSelectedView({ data }: { data: unknown }) {
  const d = o(data);
  const selected = (
    Array.isArray(d["selected"]) ? d["selected"] : Array.isArray(d["rules"]) ? d["rules"] : []
  ) as Obj[];
  const always = (Array.isArray(d["always_on"]) ? d["always_on"] : []) as Obj[];
  return (
    <div className="space-y-2">
      {selected.length ? (
        <RulePills rules={selected} />
      ) : (
        <p className="text-muted-foreground">No optional rules apply.</p>
      )}
      {always.length > 0 && (
        <div>
          <p className="mb-1 text-[11px] text-muted-foreground">Always on</p>
          <RulePills rules={always} />
        </div>
      )}
      <Rationale text={d["reasoning"]} />
    </div>
  );
}

export function RulesSelectedCard({ data }: { data: unknown }) {
  return (
    <CardShell icon={Shield} title="Rules">
      <RulesSelectedView data={data} />
    </CardShell>
  );
}

export function RuleOutcomesCard({ data }: { data: unknown }) {
  const rows = (
    Array.isArray(data) ? data : ((o(data)["rows"] as unknown[] | undefined) ?? [])
  ) as Obj[];
  if (!rows.length) return null;
  const violated = rows.filter((r) => s(r["outcome"]) === "violated").length;
  return (
    <CardShell icon={Shield} title="Rule checks" tone={violated ? "warn" : "ok"}>
      <ul className="space-y-1">
        {rows.map((r, i) => {
          const outcome = s(r["outcome"]);
          const ok = outcome === "passed" || outcome === "repaired" || outcome === "skipped";
          return (
            <li key={i} className="flex items-start gap-1.5">
              {ok ? (
                <CheckCircle2 className="mt-px h-3.5 w-3.5 text-emerald-400" />
              ) : (
                <XCircle className="mt-px h-3.5 w-3.5 text-red-400" />
              )}
              <span>
                <b>{s(r["name"] ?? r["rule_id"])}</b> · {outcome}
                {r["message"] ? (
                  <span className="text-muted-foreground"> — {s(r["message"])}</span>
                ) : null}
              </span>
            </li>
          );
        })}
      </ul>
    </CardShell>
  );
}
