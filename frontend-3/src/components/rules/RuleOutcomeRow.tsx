/**
 * What the agent's rules decided on one turn, shown under the answer. Collapsed, it names only what
 * needs attention ("1 fixed: Personal data redaction") and counts the rest; expanded, it lists every
 * rule's result.
 */
import { useState } from "react";
import { ChevronDown, ChevronRight, Scale } from "lucide-react";

import type { RuleOutcome } from "@/types";

import { OUTCOME_META, OutcomePill } from "./RulePills";

const ATTENTION = ["blocked", "warned", "fixed"];

export function RuleOutcomeRow({ outcomes }: { outcomes: RuleOutcome[] | null | undefined }) {
  const [open, setOpen] = useState(false);
  if (!outcomes?.length) return null;
  const attention = ATTENTION.map((k) => ({
    k,
    items: outcomes.filter((o) => o.outcome === k),
  })).filter((g) => g.items.length);
  const rest = outcomes.length - attention.reduce((s, g) => s + g.items.length, 0);
  const summary = [
    ...attention.map(
      (g) =>
        `${g.items.length} ${(OUTCOME_META[g.k]?.label ?? g.k).toLowerCase()}: ${g.items.map((o) => o.name ?? o.rule_id).join(", ")}`,
    ),
    ...(rest
      ? [`${rest} ${attention.length ? "other" : "rule"}${rest === 1 ? "" : "s"} passed`]
      : []),
  ].join(" · ");
  return (
    <div className="mt-1 text-xs text-muted-foreground">
      <button
        type="button"
        className="flex items-center gap-1 hover:text-foreground"
        onClick={() => setOpen(!open)}
      >
        {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        <Scale className="h-3 w-3" /> {summary}
      </button>
      {open && (
        <ul className="mt-1 space-y-1 pl-5">
          {outcomes.map((o, i) => (
            <li key={`${o.rule_id}-${i}`} className="flex items-start gap-2">
              <OutcomePill outcome={o.outcome} />
              <span className="text-foreground">{o.name ?? o.rule_id}</span>
              {o.message && <span className="min-w-0 flex-1">{o.message}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
