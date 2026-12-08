/**
 * Shows the tier the orchestrator decided (foundation, domain or use case) in place of a manual
 * picker: the identity layer classifies each new agent from the request.
 */
import { useQuery } from "@tanstack/react-query";
import { Layers } from "lucide-react";

import { ontologyApi } from "@/api";
import { cn } from "@/lib/utils";

const FALLBACK: Record<string, string> = {
  foundation: "Foundation",
  domain: "Domain",
  use_case: "Use case",
};

export function useTierLabels(): Record<string, string> {
  const q = useQuery({
    queryKey: ["ontology-tiers"],
    queryFn: ontologyApi.tiers,
    staleTime: 300_000,
  });
  const out = { ...FALLBACK };
  for (const t of q.data ?? []) out[t.value] = t.label;
  return out;
}

export function AutoTierChip({
  tier,
  className,
}: {
  tier: string | null | undefined;
  className?: string | undefined;
}) {
  const labels = useTierLabels();
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-[11px] text-muted-foreground",
        className,
      )}
    >
      <Layers className="h-3 w-3" />
      {tier ? (labels[tier] ?? tier) : "Tier: decided automatically"}
    </span>
  );
}

/** The tier is not chosen by hand any more; this shows what was (or will be) decided. */
export function TierSelector({ value }: { value?: string | null | undefined }) {
  return <AutoTierChip tier={value} />;
}
