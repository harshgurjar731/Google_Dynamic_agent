/**
 * The visual workflow builder: a graph canvas with drag-and-drop from the palette, an inspector,
 * settings, a script preview, rules, publish, scenario testing and agent evaluation. It runs in
 * create or edit mode. The definition is the single source of truth: nodes and edges are derived
 * from it on every render, and canvas changes are written back into it.
 *
 * - A new agent step is named after the agent, so the card and compiled module read naturally.
 * - A new activity is created after the selected step, its code written to fit between that step
 *   and the steps it leads to.
 * - A dropped node is centred under the cursor.
 * - A rename follows every reference: edges, branches and the entry step.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import type { Connection, EdgeChange, NodeChange } from "@xyflow/react";
import {
  Bot,
  Code2,
  FlaskConical,
  GitFork,
  LayoutGrid,
  Loader2,
  Rocket,
  Save,
  Scale,
  Settings2,
  X,
} from "lucide-react";
import { toast } from "sonner";

import { workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { rulesApi } from "@/api/rules";
import { runsApi } from "@/api/runs";
import { GraphCanvas } from "@/components/graph/GraphCanvas";
import { stepsToGraph } from "@/components/graph/fromDefinition";
import { layoutGraph, NODE_HEIGHT, NODE_WIDTH } from "@/components/graph/layout";
import { summarizeStep } from "@/components/graph/stepSummary";
import type { StepFlowEdge, StepFlowNode } from "@/components/graph/types";
import { RuleSelector } from "@/components/rules/RuleSelector";
import { CodeBlock } from "@/components/shared/CodeBlock";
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
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { trackStartedRun } from "@/lib/runs/connections";
import { cn } from "@/lib/utils";
import type {
  BuilderCatalog,
  StepType,
  ValidationIssue,
  WorkflowDefinition,
  WorkflowStep,
} from "@/types";

import {
  BuilderPalette,
  PaletteToggle,
  parsePaletteItem,
  type PaletteItem,
} from "./BuilderPalette";
import { MAX_STEPS, WORKFLOW_NAME_RE } from "./builderModel";
import { CreateAgentModal, CreateToolModal, type SynthesisedTool } from "./CreateModals";
import { ScenarioTestPanel } from "./ScenarioTestPanel";
import { StepInspector } from "./StepInspector";
import { IssueList } from "./ValidationPanel";

// ── helpers ───────────────────────────────────────────────────────────

/** Gives every step a position, laying out with dagre only when some are missing. */
export function ensureLayout(def: WorkflowDefinition): WorkflowDefinition {
  const layout = def.ui_layout ?? {};
  if (def.steps.every((s) => layout[s.id])) return def;
  const { nodes, edges } = stepsToGraph(def);
  const placed = layoutGraph(nodes, edges);
  const next = { ...layout };
  for (const n of placed)
    if (!next[n.id]) next[n.id] = { x: Math.round(n.position.x), y: Math.round(n.position.y) };
  return { ...def, ui_layout: next };
}

export function defaultConfig(type: StepType): Record<string, unknown> {
  switch (type) {
    case "agent":
      return { query_template: "{{input.query}}" };
    case "tool":
      return { arguments: {} };
    case "connector":
      return { arguments_template: {} };
    case "condition":
      return { expression: "" };
    case "transform":
      return { transform_code: "" };
    case "human_review":
      return { title: "Review", instructions: "", sla_seconds: 86400, on_timeout: "fail" };
  }
}

export function blankStep(id: string, type: StepType): WorkflowStep {
  return { id, type, config: defaultConfig(type), next_steps: [] };
}

export function stepIdBase(item: Pick<PaletteItem, "type" | "label">): string {
  const base =
    item.type === "agent" || item.type === "tool"
      ? item.label
          .toLowerCase()
          .replace(/[^a-z0-9]+/g, "_")
          .replace(/^_+|_+$/g, "")
      : item.type;
  const clean = base.replace(/^[^a-z]+/, "");
  return (clean || item.type).slice(0, 48);
}

export function uniqueStepId(base: string, taken: Iterable<string>): string {
  const used = new Set(taken);
  if (!used.has(base)) return base;
  for (let i = 2; ; i++) if (!used.has(`${base}_${i}`)) return `${base}_${i}`;
}

export function stepFromItem(
  item: PaletteItem,
  id: string,
  catalog: BuilderCatalog | null | undefined,
): WorkflowStep {
  const step = blankStep(id, item.type);
  if (item.type === "agent") {
    const agent = catalog?.agents.find((a) => a.id === item.ref);
    step.config = { ...step.config, agent_id: item.ref, agent_name: agent?.name ?? item.label };
  } else if (item.type === "tool") {
    step.config = { ...step.config, tool_name: item.ref };
  }
  return step;
}

/** Below the lowest node, so a clicked palette item never lands on top of another. */
export function nextFreePosition(def: WorkflowDefinition): { x: number; y: number } {
  const ys = Object.values(def.ui_layout ?? {});
  if (!ys.length) return { x: 0, y: 0 };
  const maxY = Math.max(...ys.map((p) => p.y));
  const x = ys.find((p) => p.y === maxY)?.x ?? 0;
  return { x, y: maxY + NODE_HEIGHT + 48 };
}

export function isTypingTarget(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  if (!el) return false;
  return (
    el.isContentEditable ||
    ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) ||
    !!el.closest("[role=dialog]")
  );
}

function renameStep(def: WorkflowDefinition, from: string, to: string): WorkflowDefinition {
  const swap = (x: unknown) => (x === from ? to : x);
  const steps = def.steps.map((s) => {
    const config = { ...s.config };
    for (const k of ["true_step", "false_step", "review_of"])
      if (k in config) config[k] = swap(config[k]);
    return {
      ...s,
      id: s.id === from ? to : s.id,
      next_steps: s.next_steps.map((n) => (n === from ? to : n)),
      config,
    };
  });
  const layout = { ...(def.ui_layout ?? {}) };
  if (layout[from]) {
    layout[to] = layout[from]!;
    delete layout[from];
  }
  return {
    ...def,
    steps,
    entry_step: def.entry_step === from ? to : def.entry_step,
    ui_layout: layout,
  };
}

function removeSteps(def: WorkflowDefinition, ids: Set<string>): WorkflowDefinition {
  const clear = (x: unknown) => (typeof x === "string" && ids.has(x) ? undefined : x);
  const steps = def.steps
    .filter((s) => !ids.has(s.id))
    .map((s) => {
      const config = { ...s.config };
      for (const k of ["true_step", "false_step", "review_of"]) {
        const v = clear(config[k]);
        if (v === undefined) delete config[k];
      }
      return { ...s, next_steps: s.next_steps.filter((n) => !ids.has(n)), config };
    });
  const layout = { ...(def.ui_layout ?? {}) };
  for (const id of ids) delete layout[id];
  const entry = def.entry_step && ids.has(def.entry_step) ? (steps[0]?.id ?? null) : def.entry_step;
  return { ...def, steps, ui_layout: layout, entry_step: entry };
}

/** Removes the link an edge draws: a next step or a condition branch. */
function unlink(
  def: WorkflowDefinition,
  edge: Pick<StepFlowEdge, "source" | "target" | "data">,
): WorkflowDefinition {
  return {
    ...def,
    steps: def.steps.map((s) => {
      if (s.id !== edge.source) return s;
      const branch = edge.data?.branch;
      if (branch) {
        const config = { ...s.config };
        delete config[branch === "true" ? "true_step" : "false_step"];
        return { ...s, config };
      }
      return { ...s, next_steps: s.next_steps.filter((n) => n !== edge.target) };
    }),
  };
}

/** The element the canvas is full-screened into, so dialogs can portal inside it. */
export function useFullscreenElement(): Element | null {
  const [el, setEl] = useState<Element | null>(null);
  useEffect(() => {
    const on = () => setEl(document.fullscreenElement);
    document.addEventListener("fullscreenchange", on);
    return () => document.removeEventListener("fullscreenchange", on);
  }, []);
  return el;
}

/** A dialog that still shows while the canvas is full screen. */
export function CanvasDialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  className,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const container = useFullscreenElement();
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal container={container ?? undefined}>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/60" />
        <DialogPrimitive.Content
          className={cn(
            "fixed top-1/2 left-1/2 z-50 flex max-h-[88vh] w-[min(960px,94vw)] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 rounded-xl border border-border bg-background p-5 shadow-xl",
            className,
          )}
        >
          <div className="flex items-start justify-between gap-3">
            <div>
              <DialogPrimitive.Title className="text-base font-semibold">
                {title}
              </DialogPrimitive.Title>
              {description && (
                <DialogPrimitive.Description className="text-sm text-muted-foreground">
                  {description}
                </DialogPrimitive.Description>
              )}
            </div>
            <DialogPrimitive.Close
              className="rounded-md p-1 text-muted-foreground hover:text-foreground"
              aria-label="Close"
            >
              <X className="h-4 w-4" />
            </DialogPrimitive.Close>
          </div>
          <div className="custom-scrollbar min-h-0 flex-1 overflow-y-auto">{children}</div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

// ── header and settings ───────────────────────────────────────────────

export function BuilderHeader({
  title,
  subtitle,
  dirty,
  actions,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  dirty?: boolean;
  actions: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-2.5">
      <div className="min-w-0">
        <h1 className="flex items-center gap-2 truncate text-lg font-semibold">
          {title}
          {dirty && (
            <span className="rounded-full bg-amber-500/15 px-2 py-px text-[10px] font-normal text-amber-300">
              unsaved
            </span>
          )}
        </h1>
        {subtitle && <p className="truncate text-xs text-muted-foreground">{subtitle}</p>}
      </div>
      <div className="flex flex-wrap items-center gap-1.5">{actions}</div>
    </div>
  );
}

function WorkflowSettings({
  definition,
  mode,
  onChange,
}: {
  definition: WorkflowDefinition;
  mode: "create" | "edit";
  onChange: (next: WorkflowDefinition) => void;
}) {
  const [schemaText, setSchemaText] = useState(() =>
    JSON.stringify(definition.input_schema ?? [], null, 2),
  );
  const [varsText, setVarsText] = useState(() =>
    JSON.stringify(definition.variables ?? {}, null, 2),
  );
  const [error, setError] = useState<string | null>(null);
  const parse = (text: string, kind: "array" | "object"): unknown => {
    try {
      const v = JSON.parse(text || (kind === "array" ? "[]" : "{}")) as unknown;
      if (kind === "array" ? !Array.isArray(v) : !v || typeof v !== "object" || Array.isArray(v)) {
        setError(
          kind === "array" ? "Inputs must be a JSON array." : "Variables must be a JSON object.",
        );
        return undefined;
      }
      setError(null);
      return v;
    } catch {
      setError("Not valid JSON yet.");
      return undefined;
    }
  };
  return (
    <div className="space-y-4">
      <div className="space-y-1.5">
        <Label>Name</Label>
        <Input
          value={definition.name}
          disabled={mode === "edit"}
          className="font-mono"
          onChange={(e) => onChange({ ...definition, name: e.target.value.toLowerCase() })}
        />
        <p className="text-[11px] text-muted-foreground">
          {mode === "edit"
            ? "A saved workflow keeps its name; copy it to rename."
            : "Lower-case letters, digits and underscores, starting with a letter."}
        </p>
      </div>
      <div className="space-y-1.5">
        <Label>Description</Label>
        <Textarea
          rows={3}
          value={definition.description ?? ""}
          onChange={(e) => onChange({ ...definition, description: e.target.value })}
        />
      </div>
      <div className="space-y-1.5">
        <Label>Entry step</Label>
        <Select
          value={definition.entry_step ?? definition.steps[0]?.id ?? ""}
          onValueChange={(v) => onChange({ ...definition, entry_step: v })}
        >
          <SelectTrigger>
            <SelectValue placeholder="The first step" />
          </SelectTrigger>
          <SelectContent>
            {definition.steps.map((s) => (
              <SelectItem key={s.id} value={s.id}>
                {s.id}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-1.5">
        <Label>Inputs</Label>
        <Textarea
          rows={6}
          value={schemaText}
          spellCheck={false}
          className="font-mono text-[11px]"
          onChange={(e) => {
            setSchemaText(e.target.value);
            const v = parse(e.target.value, "array");
            if (v !== undefined)
              onChange({ ...definition, input_schema: v as WorkflowDefinition["input_schema"] });
          }}
        />
        <p className="text-[11px] text-muted-foreground">
          {
            '[{"name": "query", "type": "string", "required": true}] — type "document" takes uploaded files.'
          }
        </p>
      </div>
      <div className="space-y-1.5">
        <Label>Variables</Label>
        <Textarea
          rows={4}
          value={varsText}
          spellCheck={false}
          className="font-mono text-[11px]"
          onChange={(e) => {
            setVarsText(e.target.value);
            const v = parse(e.target.value, "object");
            if (v !== undefined)
              onChange({ ...definition, variables: v as Record<string, unknown> });
          }}
        />
      </div>
      {error && <p className="text-xs text-amber-300">{error}</p>}
    </div>
  );
}

// ── the builder ───────────────────────────────────────────────────────

type Panel = "settings" | "script" | "rules" | "test" | "issues" | null;

export function WorkflowBuilder({
  mode,
  initial,
}: {
  mode: "create" | "edit";
  initial: WorkflowDefinition;
}) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const catalogQ = useQuery({
    queryKey: ["builder-catalog"],
    queryFn: workflowsApi.builderCatalog,
    staleTime: 30_000,
  });
  const catalog = catalogQ.data;

  const [definition, setDefinition] = useState<WorkflowDefinition>(() => ensureLayout(initial));
  const [saved, setSaved] = useState<string>(() => JSON.stringify(ensureLayout(initial)));
  const [selected, setSelected] = useState<string | null>(null);
  const [paletteOpen, setPaletteOpen] = useState(true);
  const [panel, setPanel] = useState<Panel>(null);
  const [issues, setIssues] = useState<ValidationIssue[]>([]);
  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [script, setScript] = useState<string | null>(null);
  const [verifyRunId, setVerifyRunId] = useState<string | null>(null);
  const [agentModal, setAgentModal] = useState(false);
  const [toolModal, setToolModal] = useState(false);
  const dirty = JSON.stringify(definition) !== saved;

  // Fan-outs the compiler cannot run are fixed on load, before the user edits.
  const loadFixed = useRef(false);
  useEffect(() => {
    if (mode !== "edit" || loadFixed.current || !initial.steps.length) return;
    loadFixed.current = true;
    workflowsApi
      .fixFanOuts(initial)
      .then((r) => {
        if (!r.changes.length) return;
        setDefinition(ensureLayout(r.definition));
        toast.info(`Loaded the workflow with ${r.changes.length} applied fix(es).`, {
          description: r.changes.join("\n"),
        });
      })
      .catch(() => undefined);
  }, [mode, initial]);

  // Debounced validation.
  useEffect(() => {
    if (!definition.steps.length) {
      setIssues([]);
      return;
    }
    const t = window.setTimeout(() => {
      workflowsApi
        .validate(definition)
        .then((r) => setIssues(r.issues ?? [...(r.errors ?? []), ...(r.warnings ?? [])]))
        .catch(() => undefined);
    }, 700);
    return () => window.clearTimeout(t);
  }, [definition]);

  const update = useCallback(
    (fn: (d: WorkflowDefinition) => WorkflowDefinition) => setDefinition((d) => fn(d)),
    [],
  );

  const graph = useMemo(() => {
    const g = stepsToGraph(definition, issues);
    const nodes = g.nodes.map((n) => ({
      ...n,
      selected: n.id === selected,
      data: {
        ...n.data,
        selected: n.id === selected,
        summary: summarizeStep(n.data.step, catalog),
      },
    }));
    return { nodes, edges: g.edges };
  }, [definition, issues, selected, catalog]);

  const addStep = useCallback(
    (item: PaletteItem, position?: { x: number; y: number }) => {
      if (definition.steps.length >= MAX_STEPS) {
        toast.error(`A workflow is capped at ${MAX_STEPS} steps.`);
        return null;
      }
      const id = uniqueStepId(
        stepIdBase(item),
        definition.steps.map((s) => s.id),
      );
      const step = stepFromItem(item, id, catalog);
      const pos = position ?? nextFreePosition(definition);
      update((d) => {
        const steps = [...d.steps];
        // Clicking an item links it after the selected step.
        if (!position && selected) {
          const i = steps.findIndex((s) => s.id === selected);
          if (i >= 0 && steps[i]!.type !== "condition")
            steps[i] = { ...steps[i]!, next_steps: [...steps[i]!.next_steps, id] };
        }
        steps.push(step);
        return {
          ...d,
          steps,
          entry_step: d.entry_step ?? (d.steps.length ? d.entry_step : id),
          ui_layout: {
            ...(d.ui_layout ?? {}),
            [id]: { x: Math.round(pos.x), y: Math.round(pos.y) },
          },
        };
      });
      setSelected(id);
      toast.success(`Added ${item.type.replace("_", " ")} step “${id}”`);
      return id;
    },
    [definition, catalog, selected, update],
  );

  const onDrop = useCallback(
    (
      e: React.DragEvent<HTMLDivElement>,
      project: (p: { x: number; y: number }) => { x: number; y: number },
    ) => {
      e.preventDefault();
      const item = parsePaletteItem(e);
      if (!item) return;
      const p = project({ x: e.clientX, y: e.clientY });
      addStep(item, { x: p.x - NODE_WIDTH / 2, y: p.y - NODE_HEIGHT / 2 });
    },
    [addStep],
  );

  const onNodesChange = useCallback(
    (changes: NodeChange<StepFlowNode>[]) => {
      const removed = new Set<string>();
      const moved: Record<string, { x: number; y: number }> = {};
      for (const c of changes) {
        if (c.type === "remove") removed.add(c.id);
        if (c.type === "position" && c.position)
          moved[c.id] = { x: Math.round(c.position.x), y: Math.round(c.position.y) };
        if (c.type === "select" && c.selected) setSelected(c.id);
      }
      if (Object.keys(moved).length)
        update((d) => ({ ...d, ui_layout: { ...(d.ui_layout ?? {}), ...moved } }));
      if (removed.size) {
        update((d) => removeSteps(d, removed));
        setSelected((s) => (s && removed.has(s) ? null : s));
      }
    },
    [update],
  );

  const onEdgesChange = useCallback(
    (changes: EdgeChange<StepFlowEdge>[]) => {
      const removed = changes.filter((c) => c.type === "remove").map((c) => c.id);
      if (!removed.length) return;
      update((d) => {
        let next = d;
        for (const id of removed) {
          const edge = graph.edges.find((e) => e.id === id);
          if (edge) next = unlink(next, edge);
        }
        return next;
      });
    },
    [graph.edges, update],
  );

  const onConnect = useCallback(
    (c: Connection) => {
      if (!c.source || !c.target || c.source === c.target) return;
      update((d) => ({
        ...d,
        steps: d.steps.map((s) => {
          if (s.id !== c.source) return s;
          if (s.type === "condition") {
            // The first link is the true branch, the second the false branch.
            if (!s.config["true_step"])
              return { ...s, config: { ...s.config, true_step: c.target } };
            if (!s.config["false_step"])
              return { ...s, config: { ...s.config, false_step: c.target } };
            toast.info("Both branches are linked; change them in the inspector.");
            return s;
          }
          return s.next_steps.includes(c.target)
            ? s
            : { ...s, next_steps: [...s.next_steps, c.target] };
        }),
      }));
    },
    [update],
  );

  const selectedStep = definition.steps.find((s) => s.id === selected) ?? null;

  const autoLayout = () => {
    const { nodes, edges } = stepsToGraph(definition);
    const placed = layoutGraph(nodes, edges);
    const layout: Record<string, { x: number; y: number }> = {};
    for (const n of placed)
      layout[n.id] = { x: Math.round(n.position.x), y: Math.round(n.position.y) };
    update((d) => ({ ...d, ui_layout: layout }));
  };

  const fixFanOuts = async () => {
    try {
      const r = await workflowsApi.fixFanOuts(definition);
      if (!r.changes.length) {
        toast.info("Nothing to change.");
        return;
      }
      setDefinition(ensureLayout(r.definition));
      toast.success("Fan-outs fixed", { description: r.changes.join("\n") });
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  const save = useCallback(async (): Promise<boolean> => {
    if (!WORKFLOW_NAME_RE.test(definition.name)) {
      toast.error(
        "The workflow name must be lower-case letters, digits and underscores, starting with a letter.",
      );
      setPanel("settings");
      return false;
    }
    if (!definition.steps.length) {
      toast.error("Add at least one step.");
      return false;
    }
    setSaving(true);
    try {
      const body = {
        ...definition,
        source: definition.source ?? "builder",
        entry_step: definition.entry_step ?? definition.steps[0]?.id ?? null,
      };
      if (mode === "create") await workflowsApi.create(body);
      else await workflowsApi.update(definition.name, body);
      setSaved(JSON.stringify(definition));
      void qc.invalidateQueries({ queryKey: ["workflow", definition.name] });
      void qc.invalidateQueries({ queryKey: ["workflows"] });
      toast.success(mode === "create" ? "Workflow created" : "Workflow saved");
      if (mode === "create")
        void navigate({
          to: "/workflows/$workflowName/edit",
          params: { workflowName: definition.name },
        });
      return true;
    } catch (e) {
      toast.error(errorMessage(e));
      return false;
    } finally {
      setSaving(false);
    }
  }, [definition, mode, navigate, qc]);

  const publish = async () => {
    if (dirty && !(await save())) return;
    setPublishing(true);
    try {
      await workflowsApi.publish(definition.name);
      toast.success("Published");
      void qc.invalidateQueries({ queryKey: ["workflows"] });
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setPublishing(false);
    }
  };

  const openScript = async () => {
    setPanel("script");
    setScript(null);
    try {
      const r = await workflowsApi.scriptPreview(definition);
      setScript(r.code);
    } catch (e) {
      setScript(`# ${errorMessage(e)}`);
    }
  };

  const startTest = async () => {
    if ((dirty || mode === "create") && !(await save())) return;
    try {
      const run = await runsApi.startWorkflowVerify(definition.name);
      trackStartedRun(run, { seen: true });
      setVerifyRunId(run.id);
      setPanel("test");
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  const evaluateAgent = async () => {
    const agentId =
      selectedStep?.type === "agent"
        ? (selectedStep.config["agent_id"] as string | undefined)
        : undefined;
    if (!agentId) return;
    try {
      const run = await runsApi.startAgentEvaluate(agentId);
      trackStartedRun(run, { seen: false });
      toast.info(
        `Evaluating ${String(selectedStep?.config["agent_name"] ?? agentId)} in the background…`,
      );
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  // Keyboard: Ctrl/Cmd+S saves, P toggles the palette, Escape clears the selection.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        void save();
        return;
      }
      if (isTypingTarget(e.target)) return;
      if (e.key === "Escape") setSelected(null);
      if (e.key.toLowerCase() === "p" && !e.ctrlKey && !e.metaKey && !e.altKey)
        setPaletteOpen((o) => !o);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [save]);

  // Warn before leaving with unsaved changes.
  useEffect(() => {
    if (!dirty) return;
    const onLeave = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", onLeave);
    return () => window.removeEventListener("beforeunload", onLeave);
  }, [dirty]);

  /** Where a new activity goes: after the selected step, before the steps it leads to. */
  const placement = useMemo(
    () =>
      selectedStep
        ? {
            definition: definition as unknown as Record<string, unknown>,
            after_step_id: selectedStep.id,
            before_step_ids: selectedStep.next_steps,
          }
        : { definition: definition as unknown as Record<string, unknown> },
    [definition, selectedStep],
  );

  const onToolCreated = (tool: SynthesisedTool) => {
    void qc.invalidateQueries({ queryKey: ["builder-catalog"] });
    const after = selectedStep;
    const id = addStep({ type: "tool", ref: tool.name, label: tool.name });
    if (!id) return;
    if (after) {
      // Insert between the selected step and the steps it led to.
      update((d) => ({
        ...d,
        steps: d.steps.map((s) => {
          if (s.id === after.id) return { ...s, next_steps: [id] };
          if (s.id === id) return { ...s, next_steps: after.next_steps.filter((n) => n !== id) };
          return s;
        }),
      }));
    }
    toast.success("Activity created");
  };

  const errors = issues.filter((i) => i.severity === "error").length;
  const warnings = issues.filter((i) => i.severity === "warning").length;

  return (
    <div className="flex h-[calc(100vh-var(--header-h,56px))] min-h-[560px] flex-col">
      <BuilderHeader
        title={<span className="font-mono">{definition.name || "new_workflow"}</span>}
        subtitle={`${definition.steps.length}/${MAX_STEPS} steps${definition.description ? ` · ${definition.description}` : ""}`}
        dirty={dirty}
        actions={
          <>
            <PaletteToggle open={paletteOpen} onToggle={() => setPaletteOpen((o) => !o)} />
            <Button
              variant="outline"
              size="sm"
              onClick={autoLayout}
              title="Lay the graph out again"
            >
              <LayoutGrid /> Layout
            </Button>
            <Button variant="outline" size="sm" onClick={() => void fixFanOuts()}>
              <GitFork /> Fix fan-outs
            </Button>
            <Button variant="outline" size="sm" onClick={() => setPanel("settings")}>
              <Settings2 /> Settings
            </Button>
            <Button variant="outline" size="sm" onClick={() => setPanel("rules")}>
              <Scale /> Rules
            </Button>
            <Button variant="outline" size="sm" onClick={() => void openScript()}>
              <Code2 /> Script
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setPanel("issues")}
              className={cn(errors ? "text-red-300" : warnings ? "text-amber-300" : "")}
            >
              {errors} error(s) · {warnings} warning(s)
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void startTest()}
              disabled={!definition.steps.length}
            >
              <FlaskConical /> Test with scenarios
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void publish()}
              disabled={publishing || mode === "create"}
            >
              {publishing ? <Loader2 className="animate-spin" /> : <Rocket />} Publish
            </Button>
            <Button size="sm" onClick={() => void save()} disabled={saving}>
              {saving ? <Loader2 className="animate-spin" /> : <Save />} Save
            </Button>
          </>
        }
      />
      <div className="flex min-h-0 flex-1">
        {paletteOpen && (
          <BuilderPalette
            catalog={catalog}
            onAdd={(item) => void addStep(item)}
            onCreateAgent={() => setAgentModal(true)}
            onCreateActivity={() => setToolModal(true)}
            onClose={() => setPaletteOpen(false)}
          />
        )}
        <div className="relative min-w-0 flex-1 p-2">
          <GraphCanvas
            nodes={graph.nodes}
            edges={graph.edges}
            catalog={catalog}
            editable
            onNodeClick={(n) => setSelected(n.id)}
            onPaneClick={() => setSelected(null)}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onDrop={onDrop}
            fitKey={definition.steps.length}
            overlay={
              !definition.steps.length ? (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center text-sm text-muted-foreground">
                  Drag an agent or activity here, or click one in the palette.
                </div>
              ) : null
            }
          />
        </div>
        {selectedStep && (
          <aside className="w-[340px] shrink-0 border-l border-border bg-background/60">
            <StepInspector
              definition={definition}
              step={selectedStep}
              catalog={catalog}
              issues={issues}
              onChange={(next) =>
                update((d) => ({
                  ...d,
                  steps: d.steps.map((s) => (s.id === selectedStep.id ? next : s)),
                }))
              }
              onRename={(from, to) => {
                update((d) => renameStep(d, from, to));
                setSelected(to);
              }}
              onDelete={() => {
                update((d) => removeSteps(d, new Set([selectedStep.id])));
                setSelected(null);
              }}
              onClose={() => setSelected(null)}
            />
            {selectedStep.type === "agent" && !!selectedStep.config["agent_id"] && (
              <div className="border-t border-border p-3">
                <Button
                  variant="outline"
                  size="sm"
                  className="w-full"
                  onClick={() => void evaluateAgent()}
                >
                  <Bot /> Evaluate this agent
                </Button>
              </div>
            )}
          </aside>
        )}
      </div>

      <Sheet open={panel === "settings"} onOpenChange={(o) => setPanel(o ? "settings" : null)}>
        <SheetContent className="custom-scrollbar w-[440px] overflow-y-auto sm:max-w-[440px]">
          <SheetHeader>
            <SheetTitle>Workflow settings</SheetTitle>
            <SheetDescription>Name, inputs and variables.</SheetDescription>
          </SheetHeader>
          <div className="px-4 pb-6">
            <WorkflowSettings definition={definition} mode={mode} onChange={setDefinition} />
          </div>
        </SheetContent>
      </Sheet>

      <Sheet open={panel === "rules"} onOpenChange={(o) => setPanel(o ? "rules" : null)}>
        <SheetContent className="custom-scrollbar w-[440px] overflow-y-auto sm:max-w-[440px]">
          <SheetHeader>
            <SheetTitle>Workflow rules</SheetTitle>
            <SheetDescription>
              Optional rules checked on every run of this workflow.
            </SheetDescription>
          </SheetHeader>
          <div className="px-4 pb-6">
            <RuleSelector
              value={definition.rules ?? []}
              onChange={(rules) => update((d) => ({ ...d, rules }))}
              scope="workflow"
              suggest={() =>
                rulesApi.suggest({
                  scope: "workflow",
                  name: definition.name,
                  description: definition.description ?? null,
                  definition: definition as unknown as Record<string, unknown>,
                })
              }
            />
          </div>
        </SheetContent>
      </Sheet>

      <Sheet open={panel === "issues"} onOpenChange={(o) => setPanel(o ? "issues" : null)}>
        <SheetContent className="custom-scrollbar w-[440px] overflow-y-auto sm:max-w-[440px]">
          <SheetHeader>
            <SheetTitle>Validation</SheetTitle>
          </SheetHeader>
          <div className="px-4 pb-6">
            {issues.length ? (
              <IssueList
                issues={issues}
                onSelect={(stepId) => {
                  setSelected(stepId);
                  setPanel(null);
                }}
              />
            ) : (
              <p className="text-sm text-muted-foreground">No issues.</p>
            )}
          </div>
        </SheetContent>
      </Sheet>

      <Sheet open={panel === "test"} onOpenChange={(o) => setPanel(o ? "test" : null)}>
        <SheetContent className="custom-scrollbar w-[560px] overflow-y-auto sm:max-w-[560px]">
          <SheetHeader>
            <SheetTitle>Test with scenarios</SheetTitle>
            <SheetDescription>
              Scenarios are designed and dry-run with connectors and reviews stubbed; a failure gets
              a proposed fix.
            </SheetDescription>
          </SheetHeader>
          <div className="px-4 pb-6">
            {verifyRunId && <ScenarioTestPanel runId={verifyRunId} />}
          </div>
        </SheetContent>
      </Sheet>

      <CanvasDialog
        open={panel === "script"}
        onOpenChange={(o) => setPanel(o ? "script" : null)}
        title="Generated script"
        description="What the workflow worker will run"
      >
        {script === null ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : (
          <CodeBlock code={script} language="python" />
        )}
      </CanvasDialog>

      <CreateAgentModal
        open={agentModal}
        onOpenChange={setAgentModal}
        onCreated={(agent) => {
          void qc.invalidateQueries({ queryKey: ["builder-catalog"] });
          addStep({ type: "agent", ref: agent.id, label: agent.name });
        }}
      />
      <CreateToolModal
        open={toolModal}
        onOpenChange={setToolModal}
        purpose="activity"
        placement={placement}
        onCreated={onToolCreated}
      />
    </div>
  );
}
