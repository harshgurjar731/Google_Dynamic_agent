import { cn } from "@/lib/utils";

/**
 * A progress bar that only fills as far as a measured value says. With no measure (null) it
 * shows a travelling segment instead of guessing.
 */
export function LiveBar({
  value,
  className,
}: {
  value: number | null | undefined;
  className?: string | undefined;
}) {
  const measured = typeof value === "number" && Number.isFinite(value);
  return (
    <div
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={measured ? Math.round(value) : undefined}
      className={cn(
        "relative h-1.5 w-full overflow-hidden rounded-full bg-muted",
        !measured && "progress-indeterminate",
        className,
      )}
    >
      {measured && (
        <div
          className="h-full rounded-full bg-primary transition-[width] duration-300 ease-out"
          style={{ width: `${Math.max(0, Math.min(100, value))}%` }}
        />
      )}
    </div>
  );
}
