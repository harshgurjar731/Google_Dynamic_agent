/**
 * `/agents/$id`: chat with one agent, and its settings. The chat streams from the orchestrator
 * (`POST /api/orchestrate/stream` with `agent_id`), keeps sessions in the browser
 * (`stores/sessions`) and sends uploaded attachments by id. The side slot shows Config or Rules,
 * one at a time, so they share a width.
 *
 * Saving runs in sequence: the configuration first, then the rules, because the rules step
 * re-applies "fix" rules to whatever the configuration save wrote. The rule selection is the
 * optional rules only; always-on and targeted rules are not part of it.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import {
  ChevronLeft,
  Loader2,
  MessageSquare,
  Save,
  Settings2,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import { toast } from "sonner";

import { connectorsApi, librariesApi, orchestratorApi, toolsApi, uploadAttachment } from "@/api";
import { agentsApi, type AgentInput } from "@/api/agents";
import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import { rulesApi } from "@/api/rules";
import { createSSEStream, parseEventData } from "@/api/sse";
import { GuardrailEditor } from "@/components/agents/GuardrailEditor";
import {
  AttachmentButton,
  PendingAttachments,
  useInputSupport,
  type PendingAttachment,
} from "@/components/chat/AttachmentChip";
import { ChatSessionSidebar } from "@/components/chat/ChatSessionSidebar";
import { Composer } from "@/components/chat/Composer";
import { MessageList } from "@/components/chat/MessageList";
import { TierSelector } from "@/components/chat/TierSelector";
import { usePageCrumbs } from "@/components/layout/pageCrumbs";
import { DomainClassificationEditor } from "@/components/ontology/DomainClassificationEditor";
import { RuleActivityList } from "@/components/rules/RuleActivityList";
import { RuleSelector } from "@/components/rules/RuleSelector";
import { ModelPicker } from "@/components/shared/ModelPicker";
import { ResizeHandle, useResizablePanel } from "@/components/shared/ResizeHandle";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { ToolCredentialsCheck } from "@/components/vault/ToolCredentialsCheck";
import { useModelConfig } from "@/lib/models";
import { useAllowed } from "@/lib/policy";
import { cn } from "@/lib/utils";
import { useSessionStore } from "@/stores/sessions";
import type {
  Agent,
  Attachment,
  AttachmentKind,
  ConnectorRef,
  GuardrailConfig,
  Message,
  RuleOutcome,
  RuleRef,
} from "@/types";

export const Route = createFileRoute("/agents/$id")({
  head: () => ({ meta: [{ title: "Agent — Agentic AI Design Patterns" }] }),
  component: AgentsIdPage,
});

// ── helpers ──────────────────────────────────────────────────────────

function newId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function toolName(t: string | Record<string, unknown>): string {
  if (typeof t === "string") return t;
  const fn = t["function"] as Record<string, unknown> | undefined;
  return String(t["name"] ?? fn?.["name"] ?? "");
}

/** Error and status events carry `{message}`, sometimes inside a string event. */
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
  return typeof data === "string" && data ? data : fallback;
}

function guessKind(file: File): AttachmentKind {
  if (file.type.startsWith("image/")) return "image";
  if (file.type.startsWith("audio/")) return "audio";
  if (file.type === "application/pdf" || /\.(pdf|docx?|pptx?|xlsx?)$/i.test(file.name))
    return "document";
  return "file";
}

interface Draft {
  name: string;
  description: string;
  instructions: string;
  model: string;
  temperature: number | null;
  top_p: number | null;
  max_tokens: number | null;
  random_seed: number | null;
  frequency_penalty: number | null;
  presence_penalty: number | null;
  knowledge_graph: boolean;
  tools: Array<string | Record<string, unknown>>;
  connectors: ConnectorRef[];
  document_library_ids: string[];
  guardrails: GuardrailConfig[] | null;
}

function draftOf(a: Agent): Draft {
  return {
    name: a.name,
    description: a.description ?? "",
    instructions: a.instructions ?? "",
    model: a.model,
    temperature: a.temperature ?? null,
    top_p: a.top_p ?? null,
    max_tokens: a.max_tokens ?? null,
    random_seed: a.random_seed ?? null,
    frequency_penalty: a.frequency_penalty ?? null,
    presence_penalty: a.presence_penalty ?? null,
    knowledge_graph: !!a.knowledge_graph,
    tools: a.tools ?? [],
    connectors: a.connectors ?? [],
    document_library_ids: a.document_library_ids ?? [],
    guardrails: a.guardrails ?? null,
  };
}

/** Only the fields that changed, so an unchanged save sends nothing. */
function changesOf(a: Agent, d: Draft): Partial<AgentInput> {
  const base = draftOf(a);
  const out: Record<string, unknown> = {};
  for (const k of Object.keys(d) as Array<keyof Draft>) {
    if (JSON.stringify(d[k]) !== JSON.stringify(base[k])) out[k] = d[k];
  }
  return out as Partial<AgentInput>;
}

function sameRefs(a: RuleRef[], b: RuleRef[]): boolean {
  return (
    JSON.stringify(a.map((r) => r.rule_id).sort()) ===
    JSON.stringify(b.map((r) => r.rule_id).sort())
  );
}

// ── field helpers ─────────────────────────────────────────────────────

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="space-y-1">
      <Label className="text-xs">{label}</Label>
      {children}
      {hint && <p className="text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

function Chip({
  on,
  onClick,
  children,
  disabled,
}: {
  on: boolean;
  onClick: () => void;
  children: ReactNode;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "max-w-full truncate rounded-full border px-2 py-0.5 text-[11px] transition-colors disabled:opacity-60",
        on
          ? "border-primary/50 bg-primary/15 text-primary"
          : "border-border text-muted-foreground hover:text-foreground",
      )}
    >
      {children}
    </button>
  );
}

function SliderField({
  label,
  value,
  onChange,
  min,
  max,
  step,
  disabled,
}: {
  label: string;
  value: number | null;
  onChange: (v: number | null) => void;
  min: number;
  max: number;
  step: number;
  disabled?: boolean;
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <Label className="text-xs">{label}</Label>
        <span className="flex items-center gap-1.5 tabular-nums text-muted-foreground">
          {value === null ? "default" : value}
          {value !== null && !disabled && (
            <button
              type="button"
              aria-label={`Reset ${label}`}
              onClick={() => onChange(null)}
              className="hover:text-foreground"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </span>
      </div>
      <Slider
        value={[value ?? min]}
        min={min}
        max={max}
        step={step}
        disabled={disabled}
        onValueChange={(v) => onChange(v[0] ?? null)}
      />
    </div>
  );
}

function NumberField({
  label,
  value,
  onChange,
  disabled,
}: {
  label: string;
  value: number | null;
  onChange: (v: number | null) => void;
  disabled?: boolean;
}) {
  return (
    <Field label={label}>
      <Input
        type="number"
        className="h-8"
        disabled={disabled}
        value={value ?? ""}
        placeholder="default"
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
      />
    </Field>
  );
}

// ── config panel ──────────────────────────────────────────────────────

function ConfigPanel({
  agent,
  draft,
  set,
  canEdit,
}: {
  agent: Agent;
  draft: Draft;
  set: (p: Partial<Draft>) => void;
  canEdit: boolean;
}) {
  const models = useModelConfig();
  const support = useInputSupport({ agent_id: agent.id, api: "conversations" });
  const tools = useQuery({ queryKey: QK.tools(), queryFn: toolsApi.list, staleTime: 30_000 });
  const connectors = useQuery({
    queryKey: QK.connectors(),
    queryFn: () => connectorsApi.list(),
    staleTime: 30_000,
  });
  const libraries = useQuery({
    queryKey: QK.libraries(),
    queryFn: librariesApi.list,
    staleTime: 30_000,
  });
  const [toolFilter, setToolFilter] = useState("");
  const chosenTools = new Set(draft.tools.map(toolName));
  const chosenConnectors = new Set(draft.connectors.map((c) => c.connector_id));
  const toggleTool = (name: string) =>
    set({
      tools: chosenTools.has(name)
        ? draft.tools.filter((t) => toolName(t) !== name)
        : [...draft.tools, name],
    });
  const toggleConnector = (id: string) =>
    set({
      connectors: chosenConnectors.has(id)
        ? draft.connectors.filter((c) => c.connector_id !== id)
        : [...draft.connectors, { connector_id: id }],
    });
  const toggleLibrary = (id: string) =>
    set({
      document_library_ids: draft.document_library_ids.includes(id)
        ? draft.document_library_ids.filter((x) => x !== id)
        : [...draft.document_library_ids, id],
    });
  const toolList = (tools.data ?? []).filter(
    (t) =>
      t.purpose !== "activity" &&
      (!toolFilter || t.name.toLowerCase().includes(toolFilter.toLowerCase())),
  );
  const ro = !canEdit;

  return (
    <div className="space-y-5">
      <section className="space-y-3">
        <Field label="Name">
          <Input
            className="h-8"
            value={draft.name}
            disabled={ro}
            onChange={(e) => set({ name: e.target.value })}
          />
        </Field>
        <Field label="Description">
          <Textarea
            rows={2}
            value={draft.description}
            disabled={ro}
            onChange={(e) => set({ description: e.target.value })}
          />
        </Field>
        <Field label="Model">
          <ModelPicker
            value={draft.model}
            onChange={(m) => set({ model: m })}
            choices={models.choices}
            catalog={models.allModels}
            disabled={ro}
          />
        </Field>
        {support.data && (
          <div className="flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
            {Object.entries(support.data.kinds).map(([kind, k]) => (
              <span
                key={kind}
                className={cn(
                  "rounded border px-1.5 py-0.5",
                  k.mode === "unsupported" ? "border-red-500/30 text-red-300" : "border-border",
                )}
              >
                {kind}: {k.mode}
              </span>
            ))}
          </div>
        )}
        <Field label="Instructions">
          <Textarea
            rows={8}
            className="font-mono text-xs"
            value={draft.instructions}
            disabled={ro}
            onChange={(e) => set({ instructions: e.target.value })}
          />
        </Field>
      </section>

      <section className="space-y-3">
        <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          Sampling
        </h3>
        <SliderField
          label="Temperature"
          value={draft.temperature}
          onChange={(v) => set({ temperature: v })}
          min={0}
          max={2}
          step={0.05}
          disabled={ro}
        />
        <SliderField
          label="Top p"
          value={draft.top_p}
          onChange={(v) => set({ top_p: v })}
          min={0}
          max={1}
          step={0.01}
          disabled={ro}
        />
        <SliderField
          label="Frequency penalty"
          value={draft.frequency_penalty}
          onChange={(v) => set({ frequency_penalty: v })}
          min={-2}
          max={2}
          step={0.1}
          disabled={ro}
        />
        <SliderField
          label="Presence penalty"
          value={draft.presence_penalty}
          onChange={(v) => set({ presence_penalty: v })}
          min={-2}
          max={2}
          step={0.1}
          disabled={ro}
        />
        <div className="grid grid-cols-2 gap-3">
          <NumberField
            label="Max tokens"
            value={draft.max_tokens}
            onChange={(v) => set({ max_tokens: v })}
            disabled={ro}
          />
          <NumberField
            label="Random seed"
            value={draft.random_seed}
            onChange={(v) => set({ random_seed: v })}
            disabled={ro}
          />
        </div>
      </section>

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
            Tools ({chosenTools.size})
          </h3>
          <Input
            value={toolFilter}
            onChange={(e) => setToolFilter(e.target.value)}
            placeholder="Filter"
            className="h-7 w-32 text-xs"
          />
        </div>
        {tools.isLoading ? (
          <Skeleton className="h-10" />
        ) : (
          <div className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto">
            {toolList.map((t) => (
              <Chip
                key={t.id}
                on={chosenTools.has(t.name)}
                onClick={() => toggleTool(t.name)}
                disabled={ro}
              >
                {t.name}
              </Chip>
            ))}
            {!toolList.length && <p className="text-xs text-muted-foreground">No tools.</p>}
          </div>
        )}
        <ToolCredentialsCheck tools={[...chosenTools].filter(Boolean)} />
      </section>

      <section className="space-y-2">
        <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          Connectors ({chosenConnectors.size})
        </h3>
        <div className="flex flex-wrap gap-1.5">
          {(connectors.data ?? []).map((c) => (
            <Chip
              key={c.id}
              on={chosenConnectors.has(c.id)}
              onClick={() => toggleConnector(c.id)}
              disabled={ro}
            >
              {c.name}
            </Chip>
          ))}
          {!connectors.isLoading && !(connectors.data ?? []).length && (
            <p className="text-xs text-muted-foreground">No connectors.</p>
          )}
        </div>
      </section>

      <section className="space-y-2">
        <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          Libraries ({draft.document_library_ids.length})
        </h3>
        <div className="flex flex-wrap gap-1.5">
          {(libraries.data ?? []).map((l) => (
            <Chip
              key={l.id}
              on={draft.document_library_ids.includes(l.id)}
              onClick={() => toggleLibrary(l.id)}
              disabled={ro}
            >
              {l.name}
            </Chip>
          ))}
          {!libraries.isLoading && !(libraries.data ?? []).length && (
            <p className="text-xs text-muted-foreground">No libraries.</p>
          )}
        </div>
        <label className="flex items-center gap-2 text-xs">
          <Switch
            checked={draft.knowledge_graph}
            disabled={ro}
            onCheckedChange={(v) => set({ knowledge_graph: v })}
          />
          Use the knowledge graph extracted from its libraries
        </label>
      </section>

      <section className="space-y-2">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          <ShieldCheck className="h-3.5 w-3.5" /> Guardrails
        </h3>
        <div className={cn(ro && "pointer-events-none opacity-70")}>
          <GuardrailEditor value={draft.guardrails} onChange={(g) => set({ guardrails: g })} />
        </div>
      </section>

      <section className="space-y-2">
        <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          Domains
        </h3>
        <DomainClassificationEditor subjectType="agent" subjectId={agent.id} />
      </section>
    </div>
  );
}

// ── rules panel ───────────────────────────────────────────────────────

function RulesPanel({
  agent,
  draft,
  value,
  onChange,
  canEdit,
}: {
  agent: Agent;
  draft: Draft;
  value: RuleRef[];
  onChange: (r: RuleRef[]) => void;
  canEdit: boolean;
}) {
  const applied = useQuery({
    queryKey: QK.agentRules(agent.id),
    queryFn: () => rulesApi.agentRules(agent.id),
  });
  const fixed = (applied.data ?? []).filter(
    (r) => r.applied_by === "always" || r.applied_by === "targeted",
  );
  return (
    <div className="space-y-5">
      {fixed.length > 0 && (
        <section className="space-y-1.5">
          <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
            Always applied
          </h3>
          <ul className="space-y-1 text-xs">
            {fixed.map((r) => (
              <li key={r.id} className="flex items-center gap-2">
                <span className="rounded bg-muted px-1.5 py-0.5 text-[10px]">
                  {r.applied_by === "always" ? "always on" : "targets this agent"}
                </span>
                <Link to="/rules/$id" params={{ id: r.id }} className="truncate hover:text-primary">
                  {r.name}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section className="space-y-1.5">
        <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          Chosen rules
        </h3>
        <div className={cn(!canEdit && "pointer-events-none opacity-70")}>
          <RuleSelector
            value={value}
            onChange={onChange}
            scope="agent"
            suggest={() =>
              rulesApi.suggest({
                scope: "agent",
                name: draft.name,
                description: draft.description,
                instructions: draft.instructions,
                model: draft.model,
              })
            }
          />
        </div>
      </section>
      <section className="space-y-1.5">
        <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          Recent decisions
        </h3>
        <RuleActivityList agentId={agent.id} />
      </section>
    </div>
  );
}

// ── chat ──────────────────────────────────────────────────────────────

function AgentChat({ agent }: { agent: Agent }) {
  const all = useSessionStore((s) => s.sessions);
  const store = useSessionStore.getState;
  const sessions = useMemo(
    () => all.filter((s) => s.type === "agent" && s.agentId === agent.id),
    [all, agent.id],
  );
  const [activeId, setActiveId] = useState<string | null>(null);
  const active = sessions.find((s) => s.id === activeId) ?? sessions[0] ?? null;
  const support = useInputSupport({ agent_id: agent.id, api: "conversations" });
  const [text, setText] = useState("");
  const [pending, setPending] = useState<PendingAttachment[]>([]);
  const [busy, setBusy] = useState(false);
  const stopRef = useRef<(() => void) | null>(null);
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
    const query = text.trim();
    const attachments = pending.flatMap((a) => (a.upload ? [a.upload] : []));
    if ((!query && !attachments.length) || busy) return;
    const sid = active?.id ?? store().createSession("agent", agent.id);
    setActiveId(sid);
    const now = new Date().toISOString();
    store().appendMessage(sid, {
      id: newId(),
      role: "user",
      content: query,
      timestamp: now,
      attachments,
    });
    const mid = newId();
    store().appendMessage(sid, {
      id: mid,
      role: "assistant",
      content: "",
      timestamp: now,
      pending: true,
      model: agent.model,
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
    const conversationId = store().sessions.find((s) => s.id === sid)?.conversationId ?? null;
    stopRef.current = createSSEStream(orchestratorApi.streamUrl, {
      method: "POST",
      body: {
        query,
        agent_id: agent.id,
        conversation_id: conversationId,
        attachments: attachments.map(({ upload_id, kind, filename, mime }) => ({
          upload_id,
          kind,
          filename,
          mime,
        })),
      },
      onEvent: (e) => {
        const data = parseEventData(e);
        switch (e.type) {
          case "text_chunk":
            update((m) => ({ content: m.content + String(data) }));
            break;
          case "thinking_chunk":
            update((m) => ({ thinking: (m.thinking ?? "") + String(data) }));
            break;
          case "conversation_id":
            store().setConversationId(sid, String(data));
            break;
          case "rule_outcomes":
            if (Array.isArray(data)) update({ rules: data as RuleOutcome[] });
            break;
          case "error":
          case "fatal_error":
            update({ error: eventMessage(data, "The agent failed.") });
            break;
          case "done":
            finish();
            break;
        }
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
    <div className="flex min-h-0 flex-1 gap-3">
      <ChatSessionSidebar
        className="hidden w-52 shrink-0 md:flex"
        sessions={sessions}
        activeId={active?.id ?? null}
        onSelect={setActiveId}
        onNew={() => setActiveId(store().createSession("agent", agent.id))}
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
              <div className="flex h-full flex-col items-center justify-center gap-2 py-20 text-center text-muted-foreground">
                <MessageSquare className="h-8 w-8" />
                <p className="text-sm">Ask {agent.name} something.</p>
                {agent.description && <p className="max-w-md text-xs">{agent.description}</p>}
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
          canSend={
            (text.trim().length > 0 || pending.some((a) => a.upload)) &&
            !pending.some((a) => a.uploading)
          }
          placeholder={`Message ${agent.name}…`}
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
      </div>
    </div>
  );
}

// ── page ──────────────────────────────────────────────────────────────

type Slot = "config" | "rules" | null;

function AgentsIdPage() {
  const { id } = Route.useParams();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const allowed = useAllowed();
  const canEdit = allowed("PATCH", `/api/agents/${id}`);
  const canDelete = allowed("DELETE", `/api/agents/${id}`);
  const canSetRules = allowed("PUT", `/api/rules/agents/${id}`);
  const q = useQuery({ queryKey: QK.agent(id), queryFn: () => agentsApi.get(id) });
  const applied = useQuery({ queryKey: QK.agentRules(id), queryFn: () => rulesApi.agentRules(id) });
  const savedRules = useMemo<RuleRef[]>(
    () =>
      (applied.data ?? [])
        .filter((r) => r.applied_by === "user" || r.applied_by === "ai")
        .map((r) => ({
          rule_id: r.id,
          source: r.applied_by === "ai" ? "ai" : "user",
          reason: r.reason || null,
        })),
    [applied.data],
  );
  const [slot, setSlot] = useState<Slot>("config");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [rules, setRules] = useState<RuleRef[] | null>(null);
  const panel = useResizablePanel({
    storageKey: "agent-config",
    defaultWidth: 400,
    min: 320,
    max: 720,
    edge: "left",
  });
  usePageCrumbs(q.data ? [{ label: "Agent Studio", to: "/agents" }, { label: q.data.name }] : null);

  useEffect(() => {
    if (q.data) setDraft(draftOf(q.data));
  }, [q.data]);
  useEffect(() => setRules(savedRules), [savedRules]);

  const save = useMutation({
    mutationFn: async () => {
      if (!q.data || !draft) return "none";
      const changes = changesOf(q.data, draft);
      const rulesChanged = rules !== null && canSetRules && !sameRefs(rules, savedRules);
      if (!Object.keys(changes).length && !rulesChanged) return "none";
      // In sequence: the rules step re-applies "fix" rules to what the configuration save wrote.
      if (Object.keys(changes).length) await agentsApi.update(id, changes);
      if (rulesChanged && rules) await rulesApi.setAgentRules(id, rules);
      return "saved";
    },
    onSuccess: async (r) => {
      if (r === "none") {
        toast.info("No changes to save");
        return;
      }
      toast.success("Agent updated");
      await Promise.all([
        qc.invalidateQueries({ queryKey: QK.agent(id) }),
        qc.invalidateQueries({ queryKey: QK.agents() }),
        qc.invalidateQueries({ queryKey: QK.agentRules(id) }),
      ]);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => agentsApi.remove(id),
    onSuccess: async () => {
      toast.success("Agent deleted");
      await qc.invalidateQueries({ queryKey: QK.agents() });
      void navigate({ to: "/agents" });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (q.isLoading) return <Skeleton className="h-[70vh]" />;
  if (!q.data) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const agent = q.data;
  const dirty =
    (!!draft && Object.keys(changesOf(agent, draft)).length > 0) ||
    (rules !== null && !sameRefs(rules, savedRules));

  return (
    <div className="flex h-[calc(100vh-7rem)] min-h-[520px] flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Link
          to="/agents"
          className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
        >
          <ChevronLeft className="h-3.5 w-3.5" /> Agent Studio
        </Link>
        <h1 className="truncate text-lg font-semibold">{agent.name}</h1>
        <TierSelector value={agent.tier} />
        {agent.version !== undefined && (
          <span className="text-xs text-muted-foreground">v{agent.version}</span>
        )}
        <div className="ml-auto flex flex-wrap gap-1.5">
          <Button
            size="sm"
            variant={slot === "config" ? "secondary" : "ghost"}
            onClick={() => setSlot(slot === "config" ? null : "config")}
          >
            <Settings2 /> Config
          </Button>
          <Button
            size="sm"
            variant={slot === "rules" ? "secondary" : "ghost"}
            onClick={() => setSlot(slot === "rules" ? null : "rules")}
          >
            <ShieldCheck /> Rules
          </Button>
          {(canEdit || canSetRules) && (
            <Button size="sm" disabled={save.isPending || !dirty} onClick={() => save.mutate()}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save
            </Button>
          )}
          {canDelete && (
            <Button
              size="sm"
              variant="ghost"
              className="text-red-400"
              disabled={remove.isPending}
              onClick={() => {
                if (
                  window.confirm(
                    `Delete the agent “${agent.name}”? Workflow steps that use it stop working.`,
                  )
                )
                  remove.mutate();
              }}
            >
              <Trash2 />
            </Button>
          )}
        </div>
      </div>
      <div className="flex min-h-0 flex-1 gap-3">
        <AgentChat agent={agent} />
        {slot && draft && (
          <aside
            className="relative hidden shrink-0 overflow-y-auto rounded-xl border border-border bg-card/60 p-4 lg:block"
            style={{ width: panel.width }}
          >
            <ResizeHandle panel={panel} label="Resize settings" />
            {slot === "config" ? (
              <ConfigPanel
                agent={agent}
                draft={draft}
                set={(p) => setDraft((d) => (d ? { ...d, ...p } : d))}
                canEdit={canEdit}
              />
            ) : (
              <RulesPanel
                agent={agent}
                draft={draft}
                value={rules ?? savedRules}
                onChange={setRules}
                canEdit={canSetRules}
              />
            )}
          </aside>
        )}
      </div>
    </div>
  );
}
