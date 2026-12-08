/**
 * Run a workflow from a dialog as a chat: the run form sends the declared inputs, the transcript
 * shows the inputs and the result, and messages go to a running execution as `user_message`
 * signals. The transcript is kept in localStorage per workflow.
 */
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Bot, Loader2, Send, Trash2, User } from "lucide-react";
import { toast } from "sonner";

import { executionsApi, workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

import { ExecutionResult } from "./result/ExecutionResult";
import { isDocumentValue } from "./runForm/fieldModel";
import { WorkflowRunForm } from "./runForm/WorkflowRunForm";

interface ChatEntry {
  role: "user" | "workflow" | "system";
  at: string;
  text?: string;
  inputs?: Array<[string, string]>;
  result?: unknown;
  executionId?: string;
  status?: string;
}

const storageKey = (name: string) => `workflow-chat:${name}`;

function loadHistory(name: string): ChatEntry[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(storageKey(name));
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    return Array.isArray(parsed) ? (parsed as ChatEntry[]).slice(-100) : [];
  } catch {
    return [];
  }
}

/** One input as the transcript shows it: a document by its name, anything else as short text. */
export function describeInput(value: unknown): string {
  if (isDocumentValue(value)) return `📄 ${value.$document.name}`;
  if (Array.isArray(value) && value.length && value.every(isDocumentValue))
    return value
      .map((v) => `📄 ${(v as { $document: { name: string } }).$document.name}`)
      .join(", ");
  if (typeof value === "string") return value;
  const text = JSON.stringify(value);
  return text.length > 300 ? `${text.slice(0, 300)}…` : text;
}

function Bubble({ entry }: { entry: ChatEntry }) {
  const mine = entry.role === "user";
  return (
    <div className={cn("flex gap-2", mine && "flex-row-reverse")}>
      <span className="mt-1 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-muted">
        {mine ? <User className="h-3.5 w-3.5" /> : <Bot className="h-3.5 w-3.5" />}
      </span>
      <div
        className={cn(
          "max-w-[85%] min-w-0 rounded-xl px-3 py-2 text-sm",
          mine
            ? "bg-primary/15"
            : entry.role === "system"
              ? "bg-red-500/10 text-red-300"
              : "bg-muted/50",
        )}
      >
        {entry.inputs && (
          <dl className="space-y-0.5 text-xs">
            {entry.inputs.map(([k, v]) => (
              <div key={k} className="flex gap-1.5">
                <dt className="font-mono text-muted-foreground">{k}:</dt>
                <dd className="min-w-0 break-words">{v}</dd>
              </div>
            ))}
          </dl>
        )}
        {entry.text && <p className="whitespace-pre-wrap">{entry.text}</p>}
        {entry.result !== undefined && (
          <ExecutionResult result={entry.result} executionId={entry.executionId} />
        )}
        {entry.executionId && (
          <p className="mt-1 font-mono text-[10px] text-muted-foreground">
            {entry.executionId}
            {entry.status ? ` · ${entry.status}` : ""}
          </p>
        )}
      </div>
    </div>
  );
}

export function WorkflowExecutionModal({
  workflowName,
  open,
  onOpenChange,
}: {
  workflowName: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const definition = useQuery({
    queryKey: ["workflow", workflowName],
    queryFn: () => workflowsApi.get(workflowName),
    enabled: open,
  });
  const [history, setHistory] = useState<ChatEntry[]>(() => loadHistory(workflowName));
  const [running, setRunning] = useState(false);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => setHistory(loadHistory(workflowName)), [workflowName]);
  useEffect(() => {
    if (typeof window === "undefined") return;
    window.localStorage.setItem(storageKey(workflowName), JSON.stringify(history.slice(-100)));
    endRef.current?.scrollIntoView({ block: "end" });
  }, [history, workflowName]);

  const push = (e: Omit<ChatEntry, "at">) =>
    setHistory((h) => [...h, { ...e, at: new Date().toISOString() }]);

  const run = async (payload: Record<string, unknown>) => {
    push({ role: "user", inputs: Object.entries(payload).map(([k, v]) => [k, describeInput(v)]) });
    setRunning(true);
    try {
      const r = await workflowsApi.execute(workflowName, { input: payload, wait_for_result: true });
      setActiveId(r.execution_id);
      push({ role: "workflow", result: r.result, executionId: r.execution_id, status: r.status });
      if (r.status === "completed" || r.status === "COMPLETED")
        toast.success("Execution completed.");
    } catch (e) {
      // A blocking prerequisite that is unmet makes the backend refuse the run: show its answer.
      push({ role: "system", text: errorMessage(e) });
    } finally {
      setRunning(false);
    }
  };

  const send = async () => {
    const text = message.trim();
    if (!text || !activeId) return;
    try {
      await executionsApi.signal(activeId, "user_message", text);
      push({ role: "user", text });
      setMessage("");
      toast.success("Message sent to execution.");
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] max-w-3xl flex-col gap-3">
        <DialogHeader>
          <DialogTitle className="font-mono">{workflowName}</DialogTitle>
          <DialogDescription>
            {definition.data?.description || "Run the workflow and read its result."}
          </DialogDescription>
        </DialogHeader>

        <div className="custom-scrollbar min-h-0 flex-1 space-y-3 overflow-y-auto pr-1">
          {history.map((e, i) => (
            <Bubble key={i} entry={e} />
          ))}
          {running && (
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" /> Running…
            </p>
          )}
          <div ref={endRef} />
        </div>

        {activeId && (
          <div className="flex gap-2">
            <Input
              value={message}
              placeholder="Message the running execution"
              onChange={(e) => setMessage(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void send();
              }}
            />
            <Button
              size="icon"
              onClick={() => void send()}
              disabled={!message.trim()}
              aria-label="Send"
            >
              <Send />
            </Button>
          </div>
        )}

        <div className="custom-scrollbar max-h-[45vh] overflow-y-auto border-t border-border pt-3">
          {definition.isLoading ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : definition.data ? (
            <WorkflowRunForm
              definition={definition.data}
              onSubmit={(p) => void run(p)}
              submitting={running}
              footer={
                history.length > 0 ? (
                  <Button variant="ghost" size="sm" onClick={() => setHistory([])}>
                    <Trash2 /> Clear chat
                  </Button>
                ) : undefined
              }
            />
          ) : (
            <p className="text-sm text-red-400">{errorMessage(definition.error)}</p>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
