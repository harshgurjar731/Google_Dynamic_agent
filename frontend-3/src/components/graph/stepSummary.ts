/**
 * Makes the builder catalog available to step nodes, so a card can show what a step is
 * configured with instead of just its id. Optional: without the catalog, cards fall back to
 * the raw config.
 */
import { createContext, useContext } from "react";

import type { BuilderCatalog, CatalogTool, WorkflowStep } from "@/types";

export const StepCatalogContext = createContext<BuilderCatalog | null>(null);

export function useStepCatalog(): BuilderCatalog | null {
  return useContext(StepCatalogContext);
}

export interface StepFact {
  label: string;
  value: string;
}

export interface StepSummary {
  title: string;
  subtitle?: string | undefined;
  facts: StepFact[];
}

function str(v: unknown): string {
  if (v === null || v === undefined) return "";
  return typeof v === "string" ? v : JSON.stringify(v);
}

export function findTool(
  catalog: BuilderCatalog | null | undefined,
  name: string,
): CatalogTool | null {
  if (!catalog || !name) return null;
  return (
    catalog.activities.find((t) => t.name === name) ??
    catalog.tools.find((t) => t.name === name) ??
    null
  );
}

export function summarizeStep(step: WorkflowStep, catalog?: BuilderCatalog | null): StepSummary {
  const c = step.config ?? {};
  const facts: StepFact[] = [];
  switch (step.type) {
    case "agent": {
      const agent = catalog?.agents.find((a) => a.id === c["agent_id"]);
      const name = agent?.name ?? str(c["agent_name"]) ?? "";
      const model = agent?.model ?? str(c["model"]);
      if (model) facts.push({ label: "Model", value: model });
      if (agent?.tools?.length) facts.push({ label: "Tools", value: agent.tools.join(", ") });
      if (c["output_schema"]) facts.push({ label: "Output", value: "structured" });
      return { title: name || step.id, subtitle: step.description ?? agent?.description, facts };
    }
    case "tool": {
      const name = str(c["tool_name"]);
      const tool = findTool(catalog, name);
      const args =
        c["arguments"] && typeof c["arguments"] === "object"
          ? Object.keys(c["arguments"] as object)
          : [];
      if (c["tool_version"]) facts.push({ label: "Version", value: str(c["tool_version"]) });
      if (args.length) facts.push({ label: "Args", value: args.join(", ") });
      else if (tool?.parameters)
        facts.push({ label: "Params", value: Object.keys(tool.parameters).join(", ") });
      return { title: name || step.id, subtitle: step.description ?? tool?.description, facts };
    }
    case "connector": {
      const conn = catalog?.connectors.find((x) => x.id === c["connector_id"]);
      const name = conn?.name ?? str(c["connector_name"]);
      if (c["tool_name"]) facts.push({ label: "Action", value: str(c["tool_name"]) });
      return { title: name || step.id, subtitle: step.description ?? undefined, facts };
    }
    case "condition": {
      if (c["expression"]) facts.push({ label: "If", value: str(c["expression"]) });
      if (c["true_step"]) facts.push({ label: "Then", value: str(c["true_step"]) });
      if (c["false_step"]) facts.push({ label: "Else", value: str(c["false_step"]) });
      return { title: step.id, subtitle: step.description ?? undefined, facts };
    }
    case "transform": {
      const code = str(c["transform_code"]);
      if (code) facts.push({ label: "Code", value: code.split("\n")[0]!.slice(0, 80) });
      return { title: step.id, subtitle: step.description ?? undefined, facts };
    }
    case "human_review": {
      if (c["reviewer_role"]) facts.push({ label: "Reviewer", value: str(c["reviewer_role"]) });
      if (c["sla_seconds"]) facts.push({ label: "SLA", value: `${str(c["sla_seconds"])}s` });
      return {
        title: str(c["title"]) || step.id,
        subtitle: step.description ?? (str(c["instructions"]) || undefined),
        facts,
      };
    }
    default:
      return { title: step.id, subtitle: step.description ?? undefined, facts };
  }
}
