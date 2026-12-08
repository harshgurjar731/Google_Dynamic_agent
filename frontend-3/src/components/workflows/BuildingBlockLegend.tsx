/** Defines the two things planners most often confuse, an activity and an agent tool, once. */
import { BLOCK } from "@/lib/terminology";
import { cn } from "@/lib/utils";

export function BuildingBlockLegend({ className }: { className?: string | undefined }) {
  return (
    <div className={cn("grid gap-2 sm:grid-cols-2", className)}>
      {[BLOCK.activity, BLOCK.agent_tool].map((b) => {
        const Icon = b.icon;
        return (
          <div key={b.key} className={cn("flex gap-2.5 rounded-lg border p-3", b.box)}>
            <Icon className={cn("mt-0.5 h-4 w-4 shrink-0", b.text)} />
            <div className="min-w-0 text-xs">
              <p className={cn("font-semibold", b.text)}>{b.label}</p>
              <p className="text-muted-foreground">{b.definition}</p>
              <p className="mt-0.5 text-muted-foreground/80">{b.placement}</p>
            </div>
          </div>
        );
      })}
    </div>
  );
}
