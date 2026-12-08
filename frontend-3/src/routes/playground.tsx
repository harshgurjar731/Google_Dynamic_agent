/**
 * `/playground`: chat directly with any model. Sessions live in the browser (`stores/sessions`).
 * Attachments travel as references (`{type: "attachment", upload_id}` content parts) and the
 * backend turns each into what the model accepts. A reply that failed or was stopped before its
 * first word has no text; the model API refuses an empty assistant message, so it is left out of
 * the history (including for sessions saved before this check).
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { createFileRoute } from "@tanstack/react-router";
import { MessageSquare, SlidersHorizontal, X } from "lucide-react";
import { toast } from "sonner";

import { chatApi, uploadAttachment, type ChatMessageIn } from "@/api";
import { errorMessage } from "@/api/client";
import { createSSEStream, parseEventData } from "@/api/sse";
import {
  AttachmentButton,
  PendingAttachments,
  useInputSupport,
  type PendingAttachment,
} from "@/components/chat/AttachmentChip";
import { ChatSessionSidebar } from "@/components/chat/ChatSessionSidebar";
import { Composer } from "@/components/chat/Composer";
import { MessageList } from "@/components/chat/MessageList";
import { ModelPicker } from "@/components/shared/ModelPicker";
import { ResizeHandle, useResizablePanel } from "@/components/shared/ResizeHandle";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { useModelConfig } from "@/lib/models";
import { cn } from "@/lib/utils";
import { useSessionStore } from "@/stores/sessions";
import type { Attachment, AttachmentKind, Message } from "@/types";

export const Route = createFileRoute("/playground")({
  head: () => ({ meta: [{ title: "Playground — Agentic AI Design Patterns" }] }),
  component: PlaygroundPage,
});

function newId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function guessKind(file: File): AttachmentKind {
  if (file.type.startsWith("image/")) return "image";
  if (file.type.startsWith("audio/")) return "audio";
  if (file.type === "application/pdf" || /\.(pdf|docx?|pptx?|xlsx?)$/i.test(file.name))
    return "document";
  return "file";
}

function eventMessage(data: unknown, fallback: string): string {
  let v = data;
  if (typeof v === "string") {
    try {
      v = JSON.parse(v) as unknown;
    } catch {
      return v as string;
    }
  }
  if (v && typeof v === "object" && typeof (v as { message?: unknown }).message === "string")
    return (v as { message: string }).message;
  return fallback;
}

/** The history the model sees: no empty assistant turns, attachments as references. */
function toHistory(messages: Message[], system: string): ChatMessageIn[] {
  const out: ChatMessageIn[] = system.trim() ? [{ role: "system", content: system.trim() }] : [];
  for (const m of messages) {
    if (m.role !== "user" && m.role !== "assistant") continue;
    if (m.role === "assistant" && !m.content.trim()) continue;
    if (m.role === "user" && m.attachments?.length) {
      out.push({
        role: "user",
        content: [
          ...(m.content ? [{ type: "text", text: m.content }] : []),
          ...m.attachments.map((a) => ({
            type: "attachment",
            upload_id: a.upload_id,
            kind: a.kind,
            filename: a.filename,
            mime: a.mime,
          })),
        ],
      });
    } else {
      out.push({ role: m.role, content: m.content });
    }
  }
  return out;
}

interface Settings {
  system: string;
  temperature: number | null;
  top_p: number | null;
  max_tokens: number | null;
  random_seed: number | null;
  stream: boolean;
  reasoning: "auto" | "off";
}

const DEFAULTS: Settings = {
  system: "",
  temperature: null,
  top_p: null,
  max_tokens: null,
  random_seed: null,
  stream: true,
  reasoning: "auto",
};

function SettingsPanel({ value, onChange }: { value: Settings; onChange: (s: Settings) => void }) {
  const set = (p: Partial<Settings>) => onChange({ ...value, ...p });
  const slider = (label: string, key: "temperature" | "top_p", max: number, step: number) => (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <Label className="text-xs">{label}</Label>
        <span className="flex items-center gap-1 tabular-nums text-muted-foreground">
          {value[key] ?? "default"}
          {value[key] !== null && (
            <button
              type="button"
              aria-label={`Reset ${label}`}
              onClick={() => set({ [key]: null })}
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </span>
      </div>
      <Slider
        value={[value[key] ?? 0]}
        min={0}
        max={max}
        step={step}
        onValueChange={(v) => set({ [key]: v[0] ?? null })}
      />
    </div>
  );
  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <Label className="text-xs">System prompt</Label>
        <Textarea
          rows={5}
          value={value.system}
          onChange={(e) => set({ system: e.target.value })}
          placeholder="Optional instructions for every reply"
        />
      </div>
      {slider("Temperature", "temperature", 2, 0.05)}
      {slider("Top p", "top_p", 1, 0.01)}
      <div className="grid grid-cols-2 gap-3">
        <div className="space-y-1">
          <Label className="text-xs">Max tokens</Label>
          <Input
            type="number"
            className="h-8"
            value={value.max_tokens ?? ""}
            placeholder="default"
            onChange={(e) =>
              set({ max_tokens: e.target.value === "" ? null : Number(e.target.value) })
            }
          />
        </div>
        <div className="space-y-1">
          <Label className="text-xs">Random seed</Label>
          <Input
            type="number"
            className="h-8"
            value={value.random_seed ?? ""}
            placeholder="none"
            onChange={(e) =>
              set({ random_seed: e.target.value === "" ? null : Number(e.target.value) })
            }
          />
        </div>
      </div>
      <div className="space-y-1">
        <Label className="text-xs">Show reasoning</Label>
        <Select
          value={value.reasoning}
          onValueChange={(v) => set({ reasoning: v as Settings["reasoning"] })}
        >
          <SelectTrigger className="h-8 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="auto">When the model sends it</SelectItem>
            <SelectItem value="off">Hidden</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <label className="flex items-center justify-between text-xs">
        Stream the reply
        <Switch checked={value.stream} onCheckedChange={(v) => set({ stream: v })} />
      </label>
      <Button variant="outline" size="sm" onClick={() => onChange(DEFAULTS)}>
        Reset settings
      </Button>
    </div>
  );
}

function PlaygroundPage() {
  const models = useModelConfig();
  const all = useSessionStore((s) => s.sessions);
  const store = useSessionStore.getState;
  const sessions = useMemo(() => all.filter((s) => s.type === "chat"), [all]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const active = sessions.find((s) => s.id === activeId) ?? sessions[0] ?? null;
  const [model, setModel] = useState("");
  const [picked, setPicked] = useState(false);
  const [settings, setSettings] = useState<Settings>(DEFAULTS);
  const [showSettings, setShowSettings] = useState(true);
  const [text, setText] = useState("");
  const [pending, setPending] = useState<PendingAttachment[]>([]);
  const [busy, setBusy] = useState(false);
  const stopRef = useRef<(() => void) | null>(null);
  const panel = useResizablePanel({
    storageKey: "playground-settings",
    defaultWidth: 320,
    min: 260,
    max: 560,
    edge: "left",
  });
  const support = useInputSupport(model ? { model, api: "chat" } : { api: "chat" });

  // Adopt the configured default once it arrives, unless the user already picked.
  useEffect(() => {
    if (!picked) setModel(models.chatDefaultModel);
  }, [picked, models.chatDefaultModel]);
  useEffect(() => () => stopRef.current?.(), []);

  const addFiles = (files: File[]) => {
    for (const file of files) {
      const key = newId();
      const preview = file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined;
      setPending((p) => [
        ...p,
        { key, filename: file.name, kind: guessKind(file), preview, uploading: true },
      ]);
      uploadAttachment(file)
        .then((r) => {
          const upload: Attachment = {
            upload_id: r.upload_id,
            kind: r.kind,
            filename: r.filename,
            mime: r.mime,
            size: r.size,
            url: r.url,
            preview,
          };
          setPending((p) =>
            p.map((a) => (a.key === key ? { ...a, kind: r.kind, uploading: false, upload } : a)),
          );
        })
        .catch((e: unknown) => {
          toast.error(`${file.name}: ${errorMessage(e)}`);
          setPending((p) => p.filter((a) => a.key !== key));
        });
    }
  };

  const send = () => {
    const content = text.trim();
    const attachments = pending.flatMap((a) => (a.upload ? [a.upload] : []));
    if ((!content && !attachments.length) || busy) return;
    const sid = active?.id ?? store().createSession("chat");
    setActiveId(sid);
    const now = new Date().toISOString();
    store().appendMessage(sid, { id: newId(), role: "user", content, timestamp: now, attachments });
    const history = toHistory(
      store().sessions.find((s) => s.id === sid)?.messages ?? [],
      settings.system,
    );
    const mid = newId();
    store().appendMessage(sid, {
      id: mid,
      role: "assistant",
      content: "",
      timestamp: now,
      pending: true,
      model,
    });
    setText("");
    setPending([]);
    setBusy(true);
    const update = (patch: Partial<Message> | ((m: Message) => Partial<Message>)) =>
      store().updateMessage(sid, mid, patch);
    const finish = () => {
      update({ pending: false });
      setBusy(false);
      stopRef.current = null;
    };
    const body = {
      model,
      messages: history,
      temperature: settings.temperature,
      top_p: settings.top_p,
      max_tokens: settings.max_tokens,
      random_seed: settings.random_seed,
    };

    if (!settings.stream) {
      chatApi
        .completions(body)
        .then((r) => update({ content: r.choices[0]?.message.content ?? "" }))
        .catch((e: unknown) => update({ error: errorMessage(e) }))
        .finally(finish);
      return;
    }
    stopRef.current = createSSEStream(chatApi.streamUrl, {
      method: "POST",
      body: { ...body, stream: true },
      onEvent: (e) => {
        const data = parseEventData(e);
        if (e.type === "text_chunk") update((m) => ({ content: m.content + String(data) }));
        else if (e.type === "thinking_chunk" && settings.reasoning === "auto")
          update((m) => ({ thinking: (m.thinking ?? "") + String(data) }));
        else if (e.type === "status")
          toast.info(eventMessage(data, "Note from the model service."));
        else if (e.type === "error") update({ error: eventMessage(data, "The model failed.") });
        else if (e.type === "done") finish();
      },
      onDone: finish,
      onError: (err) => {
        update({ error: err.message });
        finish();
      },
    });
  };

  const stop = () => {
    stopRef.current?.();
    stopRef.current = null;
    if (active) {
      const last = active.messages[active.messages.length - 1];
      if (last?.pending)
        store().updateMessage(active.id, last.id, { pending: false, error: "Stopped." });
    }
    setBusy(false);
  };

  return (
    <div className="flex h-[calc(100vh-7rem)] min-h-[520px] flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-lg font-semibold">Playground</h1>
        <span className="text-xs text-muted-foreground">
          Chat with a model directly — no agent, tools or rules.
        </span>
        <div className="ml-auto flex items-center gap-2">
          <ModelPicker
            className="w-64"
            value={model}
            onChange={(m) => {
              setPicked(true);
              setModel(m);
            }}
            choices={models.choices}
            catalog={models.allModels}
          />
          <Button
            size="sm"
            variant={showSettings ? "secondary" : "ghost"}
            onClick={() => setShowSettings((v) => !v)}
          >
            <SlidersHorizontal /> Settings
          </Button>
        </div>
      </div>
      <div className="flex min-h-0 flex-1 gap-3">
        <ChatSessionSidebar
          className="hidden w-52 shrink-0 md:flex"
          sessions={sessions}
          activeId={active?.id ?? null}
          onSelect={setActiveId}
          onNew={() => setActiveId(store().createSession("chat"))}
          onRename={(sid, title) => store().renameSession(sid, title)}
          onDelete={(sid) => {
            store().removeSession(sid);
            if (sid === activeId) setActiveId(null);
          }}
        />
        <div className="flex min-w-0 flex-1 flex-col">
          <div className="min-h-0 flex-1 overflow-y-auto pr-1">
            <MessageList
              messages={active?.messages ?? []}
              support={support.data}
              empty={
                <div className="flex flex-col items-center justify-center gap-2 py-20 text-center text-muted-foreground">
                  <MessageSquare className="h-8 w-8" />
                  <p className="text-sm">Send a message to start.</p>
                </div>
              }
            />
          </div>
          <Composer
            className="mt-3"
            value={text}
            onChange={setText}
            onSend={send}
            onStop={stop}
            busy={busy}
            disabled={!model}
            canSend={
              (text.trim().length > 0 || pending.some((a) => a.upload)) &&
              !pending.some((a) => a.uploading)
            }
            above={
              pending.length ? (
                <PendingAttachments
                  items={pending}
                  support={support.data}
                  onRemove={(k) => setPending((p) => p.filter((a) => a.key !== k))}
                />
              ) : undefined
            }
            left={<AttachmentButton count={pending.length} onFiles={addFiles} disabled={busy} />}
          />
          {support.data && (
            <p className="mt-1 flex flex-wrap gap-x-3 px-2 text-[11px] text-muted-foreground">
              {Object.entries(support.data.kinds).map(([kind, k]) => (
                <span key={kind} className={cn(k.mode === "unsupported" && "text-red-300")}>
                  {kind}: {k.mode}
                </span>
              ))}
            </p>
          )}
        </div>
        {showSettings && (
          <aside
            className="relative hidden shrink-0 overflow-y-auto rounded-xl border border-border bg-card/60 p-4 lg:block"
            style={{ width: panel.width }}
          >
            <ResizeHandle panel={panel} label="Resize settings" />
            <SettingsPanel value={settings} onChange={setSettings} />
          </aside>
        )}
      </div>
    </div>
  );
}
