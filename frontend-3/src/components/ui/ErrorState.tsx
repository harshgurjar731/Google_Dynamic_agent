import { AlertTriangle, RefreshCw } from "lucide-react";

import { errorMessage } from "@/api/client";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/** A red card with the API error message and an optional Retry button. */
export function ErrorState({
  error,
  onRetry,
  className,
  title = "Something went wrong",
}: {
  error: unknown;
  onRetry?: (() => void) | undefined;
  className?: string | undefined;
  title?: string;
}) {
  return (
    <div
      role="alert"
      className={cn(
        "flex items-start gap-3 rounded-xl border border-red/30 bg-red/5 p-4 text-sm",
        className,
      )}
    >
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-red" />
      <div className="min-w-0 flex-1">
        <p className="font-medium text-foreground">{title}</p>
        <p className="mt-1 break-words text-muted-foreground">{errorMessage(error)}</p>
        {onRetry && (
          <Button variant="outline" size="sm" className="mt-3" onClick={onRetry}>
            <RefreshCw className="h-3.5 w-3.5" />
            Retry
          </Button>
        )}
      </div>
    </div>
  );
}

/** A single line with the error message. */
export function InlineError({
  error,
  className,
}: {
  error: unknown;
  className?: string | undefined;
}) {
  if (!error) return null;
  return <p className={cn("text-xs text-red", className)}>{errorMessage(error)}</p>;
}
