/** The chat transcript: user and assistant bubbles with markdown, attachments, thinking and rule outcomes. */
import { useEffect, useRef } from "react";
import { Bot, Brain, ChevronRight, Loader2, User, Wrench } from "lucide-react";

import { RuleOutcomeRow } from "@/components/rules/RuleOutcomeRow";
import { cn } from "@/lib/utils";
import type { InputSupport, Message } from "@/types";

import { AttachmentChipView } from "./AttachmentChip";
import { Markdown } from "./Markdown";

function Thinking({ text }: { text: string }) {
  return (
    <details className="group mb-2 rounded-md border border-border bg-muted/30 px-2 py-1 text-xs">
      <summary className="flex cursor-pointer list-none items-center gap-1 text-muted-foreground">
        <ChevronRight className="h-3 w-3 transition-transform group-open:rotate-90" />
        <Brain className="h-3 w-3" /> Thinking
      </summary>
      <p className="mt-1 whitespace-pre-wrap text-muted-foreground">{text}</p>
    </details>
  );
}

function ToolCalls({ tools }: { tools: NonNullable<Message["tools"]> }) {
  return (
    <div className="mb-2 space-y-1">
      {tools.map((t, i) => (
        <details key={i} className="rounded-md border border-border bg-muted/30 px-2 py-1 text-xs">
          <summary className="flex cursor-pointer list-none items-center gap-1">
            <Wrench className="h-3 w-3" /> <span className="font-mono">{t.name}</span>
            {t.error && <span className="text-red-300">failed</span>}
          </summary>
          <pre className="custom-scrollbar mt-1 max-h-48 overflow-auto text-[11px] whitespace-pre-wrap">
            {JSON.stringify({ arguments: t.arguments, result: t.result, error: t.error }, null, 2)}
          </pre>
        </details>
      ))}
    </div>
  );
}

export function MessageBubble({
  message,
  support,
}: {
  message: Message;
  support?: InputSupport | null | undefined;
}) {
  const mine = message.role === "user";
  return (
    <div className={cn("flex gap-2.5", mine && "flex-row-reverse")}>
      <span
        className={cn(
          "mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full",
          mine ? "bg-muted" : "bg-primary/15 text-primary",
        )}
      >
        {mine ? <User className="h-3.5 w-3.5" /> : <Bot className="h-3.5 w-3.5" />}
      </span>
      <div className={cn("max-w-[85%] min-w-0 space-y-1.5", mine && "items-end")}>
        {message.attachments && message.attachments.length > 0 && (
          <div className={cn("flex flex-wrap gap-1.5", mine && "justify-end")}>
            {message.attachments.map((a) => (
              <AttachmentChipView key={a.upload_id} attachment={a} support={support} />
            ))}
          </div>
        )}
        <div
          className={cn(
            "rounded-2xl px-3.5 py-2.5 text-sm",
            mine ? "bg-primary/15" : "border border-border bg-card/60",
            message.error && "border-red-500/40 bg-red-500/5",
          )}
        >
          {message.thinking && <Thinking text={message.thinking} />}
          {message.tools && message.tools.length > 0 && <ToolCalls tools={message.tools} />}
          {message.content ? (
            mine ? (
              <p className="whitespace-pre-wrap">{message.content}</p>
            ) : (
              <Markdown>{message.content}</Markdown>
            )
          ) : message.pending ? (
            <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
          ) : null}
          {message.error && <p className="mt-1 text-xs text-red-300">{message.error}</p>}
        </div>
        {message.rules && message.rules.length > 0 && <RuleOutcomeRow outcomes={message.rules} />}
        {message.model && !mine && (
          <p className="px-1 font-mono text-[10px] text-muted-foreground">{message.model}</p>
        )}
      </div>
    </div>
  );
}

export function MessageList({
  messages,
  support,
  empty,
  className,
}: {
  messages: Message[];
  support?: InputSupport | null | undefined;
  empty?: React.ReactNode;
  className?: string | undefined;
}) {
  const end = useRef<HTMLDivElement>(null);
  const last = messages[messages.length - 1];
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [messages.length, last?.content.length]);
  return (
    <div className={cn("space-y-4", className)}>
      {messages.length
        ? messages.map((m) => <MessageBubble key={m.id} message={m} support={support} />)
        : empty}
      <div ref={end} />
    </div>
  );
}
