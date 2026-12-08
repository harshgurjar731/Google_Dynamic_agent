/**
 * Settings → Process knowledge → Templates: a map of the classification (each node marked with its
 * own template, or "inherits") and the selected node's detail. Inheritance runs down the tree: a
 * node without its own template follows the nearest one above, ending at the global default.
 */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { FileCog, Loader2 } from "lucide-react";

import { errorMessage } from "@/api/client";
import { processesApi } from "@/api/processes";
import { SectionCard } from "@/components/shared/SectionCard";

import { buildMap, find, GLOBAL_KEY } from "./process-templates/model";
import { TemplateDetail } from "./process-templates/TemplateDetail";
import { TemplateMap } from "./process-templates/TemplateMap";

function HowItWorks() {
  return (
    <ul className="ml-4 list-disc space-y-0.5 text-xs text-muted-foreground">
      <li>
        A template is the shape a process document must have: the fields it needs and their types.
      </li>
      <li>Set one on any node; everything below follows it until another node sets its own.</li>
      <li>Nodes with nothing of their own use the global default.</li>
      <li>
        Changing the template that applies to a document checks it again; documents that no longer
        fit are marked stale.
      </li>
    </ul>
  );
}

export function ProcessTemplatesPanel() {
  const tree = useQuery({ queryKey: ["processes", "tree"], queryFn: processesApi.tree });
  const scopes = useQuery({
    queryKey: ["processes", "template-scopes"],
    queryFn: processesApi.templateScopes,
  });
  const builtin = useQuery({
    queryKey: ["processes", "template-for", "global"],
    queryFn: () => processesApi.templateFor("global"),
  });
  const map = useMemo(
    () => buildMap(tree.data, scopes.data, builtin.data ?? null),
    [tree.data, scopes.data, builtin.data],
  );
  const [selected, setSelected] = useState(GLOBAL_KEY);
  const node = find(map, selected) ?? map;

  if (tree.isLoading || scopes.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  if (tree.error || scopes.error)
    return <p className="text-sm text-red-400">{errorMessage(tree.error ?? scopes.error)}</p>;
  return (
    <SectionCard
      icon={FileCog}
      title="Templates"
      description="Which template checks the documents filed at each node."
    >
      <div className="space-y-4">
        <HowItWorks />
        <div className="grid gap-4 lg:grid-cols-[minmax(280px,1fr)_1.2fr]">
          <div className="rounded-lg border border-border p-2">
            <TemplateMap map={map} selected={node.key} onSelect={setSelected} />
          </div>
          <div className="rounded-lg border border-border p-4">
            <TemplateDetail map={map} node={node} onJump={setSelected} />
          </div>
        </div>
      </div>
    </SectionCard>
  );
}
