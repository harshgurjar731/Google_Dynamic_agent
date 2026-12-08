/** The legend of step types (colours and icons from `STEP_TYPE_IDENTITY`). */
import { STEP_TYPE_IDENTITY } from "@/lib/status";
import { cn } from "@/lib/utils";

const SHOWN = ["agent", "tool", "connector", "condition", "transform", "human_review"];

export function GraphLegend({
  className,
  types = SHOWN,
}: {
  className?: string | undefined;
  types?: string[];
}) {
  return (
    <div className={cn("flex flex-wrap items-center gap-2", className)}>
      {types.map((t) => {
        const id = STEP_TYPE_IDENTITY[t];
        if (!id) return null;
        const Icon = id.icon;
        return (
          <span
            key={t}
            className={cn(
              "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px]",
              id.className,
            )}
          >
            <Icon className="h-3 w-3" /> {id.label}
          </span>
        );
      })}
    </div>
  );
}
