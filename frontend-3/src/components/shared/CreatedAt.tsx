/** An item's creation date and time, with its relative age on hover. */
import { formatCreated, formatRelative } from "@/lib/status";
import { cn } from "@/lib/utils";

export function CreatedAt({
  value,
  className,
  prefix,
}: {
  value: string | number | Date | null | undefined;
  className?: string | undefined;
  prefix?: string | undefined;
}) {
  if (!value) return null;
  return (
    <span
      className={cn("text-[11px] text-muted-foreground tabular-nums", className)}
      title={formatRelative(value)}
    >
      {prefix ? `${prefix} ` : ""}
      {formatCreated(value)}
    </span>
  );
}
