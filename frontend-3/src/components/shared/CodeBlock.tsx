/** A small preformatted code block with monospace styling and an optional copy button. */
import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { toast } from "sonner";

import { cn } from "@/lib/utils";

export function CodeBlock({
  code,
  className,
  language,
  copy = true,
  maxHeight,
}: {
  code: string;
  className?: string | undefined;
  language?: string | undefined;
  copy?: boolean;
  maxHeight?: number | string | undefined;
}) {
  const [copied, setCopied] = useState(false);
  const doCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error("Couldn't copy");
    }
  };
  return (
    <div className={cn("group relative rounded-lg border border-border bg-muted/30", className)}>
      {language && (
        <span className="absolute top-1.5 left-2.5 font-mono text-[10px] text-muted-foreground uppercase">
          {language}
        </span>
      )}
      {copy && (
        <button
          type="button"
          onClick={() => void doCopy()}
          className="absolute top-1.5 right-1.5 rounded-md p-1 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 hover:bg-accent hover:text-foreground"
          aria-label="Copy"
        >
          {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
        </button>
      )}
      <pre
        className={cn(
          "custom-scrollbar overflow-auto p-3 font-mono text-xs leading-relaxed whitespace-pre",
          language && "pt-6",
        )}
        style={maxHeight !== undefined ? { maxHeight } : undefined}
      >
        <code>{code}</code>
      </pre>
    </div>
  );
}
