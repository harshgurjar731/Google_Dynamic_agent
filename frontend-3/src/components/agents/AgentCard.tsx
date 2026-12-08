/** A card for one agent in Agent Studio: name, model, tier, domains, tools and created date. */
import { Link } from "@tanstack/react-router";
import { Bot, Wrench } from "lucide-react";

import { CreatedAt } from "@/components/shared/CreatedAt";
import { cn } from "@/lib/utils";
import type { Agent, AnnotationMap } from "@/types";

/** The concept ids an agent is classified under, from its `about` and `serves` annotations. */
export function extractDomains(annotations: AnnotationMap | null | undefined): string[] {
  if (!annotations) return [];
  const out = new Set<string>();
  for (const key of ["about", "serves"]) for (const c of annotations[key] ?? []) out.add(c);
  return [...out];
}

function label(id: string): string {
  const tail = id.split(/[/:#]/).pop() ?? id;
  return tail.replace(/[_-]+/g, " ");
}

export function AgentCard({ agent, className }: { agent: Agent; className?: string | undefined }) {
  const tools = (agent.tools ?? []).map((t) =>
    typeof t === "string" ? t : String(t["name"] ?? t["tool_name"] ?? "tool"),
  );
  const domains = agent.domains ?? [];
  return (
    <Link
      to="/agents/$id"
      params={{ id: agent.id }}
      className={cn(
        "group flex h-full flex-col gap-2 rounded-xl border border-border bg-card/60 p-4 transition-colors hover:border-primary/50",
        className,
      )}
    >
      <div className="flex items-start gap-2.5">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/15 text-primary">
          <Bot className="h-4 w-4" />
        </span>
        <div className="min-w-0">
          <p className="truncate font-medium group-hover:text-primary">{agent.name}</p>
          <p className="truncate font-mono text-[11px] text-muted-foreground">{agent.model}</p>
        </div>
        {agent.tier && (
          <span className="ml-auto shrink-0 rounded-full bg-muted px-2 py-px text-[10px] text-muted-foreground">
            {agent.tier.replace("_", " ")}
          </span>
        )}
      </div>
      {agent.description && (
        <p className="line-clamp-2 text-xs text-muted-foreground">{agent.description}</p>
      )}
      {domains.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {domains.slice(0, 4).map((d) => (
            <span
              key={d}
              className="rounded-full bg-sky-500/10 px-2 py-px text-[10px] text-sky-300"
            >
              {label(d)}
            </span>
          ))}
          {domains.length > 4 && (
            <span className="text-[10px] text-muted-foreground">+{domains.length - 4}</span>
          )}
        </div>
      )}
      <div className="mt-auto flex items-center justify-between pt-1 text-[11px] text-muted-foreground">
        <span className="flex items-center gap-1">
          <Wrench className="h-3 w-3" /> {tools.length} tool(s)
        </span>
        <CreatedAt value={agent.created_at} />
      </div>
    </Link>
  );
}
