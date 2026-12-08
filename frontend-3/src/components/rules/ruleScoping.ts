/** The data behind rule categories and targeting, shared by the create dialog, the rule page and the rules list. */
import { useQuery } from "@tanstack/react-query";

import { agentsApi } from "@/api/agents";
import { workflowsApi } from "@/api";
import { rulesApi } from "@/api/rules";
import type { Rule, RuleApplies } from "@/types";

import type { Tone } from "./RulePills";

export const CATEGORY_TONE: Record<string, Tone> = {
  red: "red",
  amber: "amber",
  blue: "blue",
  green: "green",
  violet: "violet",
  slate: "slate",
  sky: "sky",
};

export const CATEGORY_COLORS = Object.keys(CATEGORY_TONE);

export const CATEGORY_ICON_CHOICES = [
  "Tag",
  "ShieldAlert",
  "Lock",
  "Wrench",
  "BadgeCheck",
  "Gauge",
  "Scale",
  "FileCheck",
  "Eye",
  "Globe",
  "Database",
  "Bot",
  "Workflow",
  "Banknote",
  "HeartPulse",
  "Landmark",
];

export function toneFor(color: string | null | undefined): Tone {
  return CATEGORY_TONE[color ?? ""] ?? "slate";
}

export function useRuleCategories() {
  return useQuery({
    queryKey: ["rules", "categories"],
    queryFn: rulesApi.categories,
    staleTime: 30_000,
  });
}

export interface TargetOption {
  id: string;
  label: string;
  kind: "agent" | "workflow";
}

export function useTargetOptions(scope: "agent" | "workflow") {
  return useQuery({
    queryKey: ["rules", "targets", scope],
    queryFn: async (): Promise<TargetOption[]> => {
      if (scope === "agent") {
        const page = await agentsApi.list({ page: 0, page_size: 200 });
        return (page.items ?? []).map((a) => ({ id: a.id, label: a.name, kind: "agent" as const }));
      }
      const list = await workflowsApi.list();
      return list.map((w) => ({ id: w.name, label: w.name, kind: "workflow" as const }));
    },
    staleTime: 30_000,
  });
}

/** The create/update fields for an "applies" choice. */
export function appliesToFields(
  applies: RuleApplies,
  targets: string[],
): { always_on: boolean; targets: string[] } {
  if (applies === "always") return { always_on: true, targets: [] };
  if (applies === "targeted") return { always_on: false, targets };
  return { always_on: false, targets: [] };
}

export function appliesOf(rule: Pick<Rule, "always_on" | "targets">): RuleApplies {
  if (rule.always_on) return "always";
  return rule.targets?.length ? "targeted" : "ai";
}

/** Rule types that only work as always-on rules (app/rules/catalog.py). */
export const ALWAYS_ON_ONLY = new Set(["reviewed_tools_only"]);
