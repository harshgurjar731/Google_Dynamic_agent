import type { StatusIdentity } from "@/lib/status";
import { cn } from "@/lib/utils";

/** A small uppercase status chip with a dot that pulses for live states. */
export function StatusPill({
  identity,
  label,
  className,
  size = "sm",
}: {
  identity: StatusIdentity;
  label?: string | undefined;
  className?: string | undefined;
  size?: "sm" | "xs";
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border font-mono font-bold uppercase tracking-wider whitespace-nowrap",
        size === "xs" ? "px-1.5 py-px text-[9px]" : "px-2 py-0.5 text-[10px]",
        identity.className,
        className,
      )}
    >
      <span
        className={cn(
          "h-1.5 w-1.5 shrink-0 rounded-full",
          identity.dot,
          identity.pulse && "animate-pulse",
        )}
      />
      {label ?? identity.label}
    </span>
  );
}
