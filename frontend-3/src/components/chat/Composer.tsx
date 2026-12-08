/** The chat input: an auto-growing textarea with send and stop, and a slot above the box. Enter sends; Shift+Enter adds a line. */
import { useEffect, useRef, type ReactNode } from "react";
import { ArrowUp, Square } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  busy = false,
  disabled = false,
  above,
  left,
  placeholder = "Message…",
  canSend,
  className,
}: {
  value: string;
  onChange: (v: string) => void;
  onSend: () => void;
  onStop?: (() => void) | undefined;
  busy?: boolean;
  disabled?: boolean;
  above?: ReactNode;
  left?: ReactNode;
  placeholder?: string;
  /** Overrides the default "has text" check, e.g. when only files are attached. */
  canSend?: boolean | undefined;
  className?: string | undefined;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 240)}px`;
  }, [value]);
  const sendable = (canSend ?? value.trim().length > 0) && !busy && !disabled;
  return (
    <div
      className={cn(
        "rounded-2xl border border-border bg-card/70 p-2 shadow-sm focus-within:border-primary/50",
        className,
      )}
    >
      {above && <div className="px-1 pb-2">{above}</div>}
      <div className="flex items-end gap-1.5">
        {left}
        <textarea
          ref={box}
          rows={1}
          value={value}
          disabled={disabled}
          placeholder={placeholder}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              if (sendable) onSend();
            }
          }}
          className="max-h-60 min-h-[36px] flex-1 resize-none bg-transparent px-2 py-2 text-sm outline-none placeholder:text-muted-foreground"
        />
        {busy && onStop ? (
          <Button
            size="icon"
            variant="outline"
            className="h-9 w-9 rounded-full"
            onClick={onStop}
            aria-label="Stop"
          >
            <Square className="h-3.5 w-3.5" />
          </Button>
        ) : (
          <Button
            size="icon"
            className="h-9 w-9 rounded-full"
            disabled={!sendable}
            onClick={onSend}
            aria-label="Send"
          >
            <ArrowUp />
          </Button>
        )}
      </div>
    </div>
  );
}
