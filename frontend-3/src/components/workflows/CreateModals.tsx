/**
 * The builder's create dialogs. CreateAgentModal creates a full agent configuration in place.
 * CreateToolModal synthesises an activity (or agent tool) from a task as a background run, placed
 * to fit the surrounding steps. Closing the dialog hands the run off; the global notification then
 * reports the outcome. A just-synthesised tool is handed to the builder before the refreshed
 * catalog lists it.
 */
import { useEffect, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2, Sparkles } from "lucide-react";
import { toast } from "sonner";

import { agentsApi, type AgentInput } from "@/api/agents";
import { librariesApi } from "@/api";
import { errorMessage } from "@/api/client";
import { rulesApi } from "@/api/rules";
import type { Placement } from "@/api/runs";
import { GuardrailEditor } from "@/components/agents/GuardrailEditor";
import { RuleSelector } from "@/components/rules/RuleSelector";
import { RunProgressCard } from "@/components/runs/RunProgress";
import { ModelPicker } from "@/components/shared/ModelPicker";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { ToolCredentialsCheck } from "@/components/vault/ToolCredentialsCheck";
import { useModelConfig } from "@/lib/models";
import { useSynthesisRun } from "@/lib/runs/useSynthesisRun";
import type { Agent, GuardrailConfig, RuleRef } from "@/types";

function Row({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <div className="space-y-1.5">
      <Label className="text-xs">{label}</Label>
      {children}
      {hint && <p className="text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

/** A 0..max slider; null leaves the model default. */
function SamplingSlider({
  label,
  value,
  onChange,
  max,
  step,
}: {
  label: string;
  value: number | null;
  onChange: (v: number | null) => void;
  max: number;
  step: number;
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <Label className="text-xs">{label}</Label>
        <span className="flex items-center gap-2 tabular-nums text-muted-foreground">
          {value === null ? "model default" : value}
          {value !== null && (
            <button type="button" className="underline" onClick={() => onChange(null)}>
              reset
            </button>
          )}
        </span>
      </div>
      <Slider
        value={[value ?? 0]}
        max={max}
        step={step}
        onValueChange={(v) => onChange(v[0] ?? null)}
      />
    </div>
  );
}

/** A whole-number field; blank leaves the model default. */
function SamplingNumber({
  label,
  value,
  onChange,
}: {
  label: string;
  value: number | null;
  onChange: (v: number | null) => void;
}) {
  return (
    <Row label={label}>
      <Input
        type="number"
        min={0}
        value={value ?? ""}
        placeholder="model default"
        className="h-8 text-xs"
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
      />
    </Row>
  );
}

function CheckRow({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: ReactNode;
}) {
  return (
    <label className="flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1 text-sm hover:bg-accent/40">
      <Checkbox checked={checked} onCheckedChange={(v) => onChange(v === true)} />
      {label}
    </label>
  );
}

export function CreateAgentModal({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (agent: Agent) => void;
}) {
  const models = useModelConfig();
  const libraries = useQuery({
    queryKey: ["libraries"],
    queryFn: librariesApi.list,
    enabled: open,
  });
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [model, setModel] = useState("");
  const [instructions, setInstructions] = useState("");
  const [temperature, setTemperature] = useState<number | null>(null);
  const [topP, setTopP] = useState<number | null>(null);
  const [maxTokens, setMaxTokens] = useState<number | null>(null);
  const [libs, setLibs] = useState<string[]>([]);
  const [knowledgeGraph, setKnowledgeGraph] = useState(false);
  const [guardrails, setGuardrails] = useState<GuardrailConfig[] | null>(null);
  const [rules, setRules] = useState<RuleRef[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setName("");
    setDescription("");
    setInstructions("");
    setTemperature(null);
    setTopP(null);
    setMaxTokens(null);
    setLibs([]);
    setKnowledgeGraph(false);
    setGuardrails(null);
    setRules([]);
  }, [open]);
  useEffect(() => {
    if (open && !model) setModel(models.defaultAgentModel);
  }, [open, model, models.defaultAgentModel]);

  const submit = async () => {
    if (!name.trim()) {
      toast.error("Give the agent a name.");
      return;
    }
    setBusy(true);
    try {
      const body: AgentInput = {
        name: name.trim(),
        model,
        instructions,
        description: description.trim() || null,
        temperature,
        top_p: topP,
        max_tokens: maxTokens,
        document_library_ids: libs,
        knowledge_graph: knowledgeGraph,
        guardrails,
        rules,
      };
      const agent = await agentsApi.create(body);
      toast.success(`Agent “${agent.name}” created`);
      onCreated(agent);
      onOpenChange(false);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="custom-scrollbar max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>New agent</DialogTitle>
          <DialogDescription>Created now and added to the workflow as a step.</DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <Row label="Name">
              <Input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Invoice reader"
              />
            </Row>
            <Row label="Model">
              <ModelPicker
                value={model}
                onChange={setModel}
                choices={models.choices}
                catalog={models.allModels}
              />
            </Row>
          </div>
          <Row label="Description">
            <Input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What it is for"
            />
          </Row>
          <Row label="Instructions">
            <Textarea
              rows={6}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
            />
          </Row>

          <details className="rounded-lg border border-border p-3">
            <summary className="cursor-pointer text-sm font-medium">Sampling</summary>
            <div className="mt-3 grid gap-4 sm:grid-cols-2">
              <SamplingSlider
                label="Temperature"
                value={temperature}
                onChange={setTemperature}
                max={2}
                step={0.05}
              />
              <SamplingSlider label="Top P" value={topP} onChange={setTopP} max={1} step={0.01} />
              <SamplingNumber label="Max output tokens" value={maxTokens} onChange={setMaxTokens} />
            </div>
          </details>

          <details className="rounded-lg border border-border p-3">
            <summary className="cursor-pointer text-sm font-medium">Knowledge</summary>
            <div className="mt-2 space-y-1">
              {(libraries.data ?? []).map((l) => (
                <CheckRow
                  key={l.id}
                  checked={libs.includes(l.id)}
                  onChange={(v) => setLibs((x) => (v ? [...x, l.id] : x.filter((y) => y !== l.id)))}
                  label={l.name}
                />
              ))}
              {libraries.isSuccess && !libraries.data.length && (
                <p className="text-xs text-muted-foreground">No document libraries yet.</p>
              )}
              <label className="flex items-center gap-2 pt-2 text-sm">
                <Switch checked={knowledgeGraph} onCheckedChange={setKnowledgeGraph} /> Use the
                knowledge graph
              </label>
            </div>
          </details>

          <details className="rounded-lg border border-border p-3">
            <summary className="cursor-pointer text-sm font-medium">
              Safety Guardrails (Moderation)
            </summary>
            <div className="mt-3">
              <GuardrailEditor value={guardrails} onChange={setGuardrails} />
            </div>
          </details>

          <details className="rounded-lg border border-border p-3">
            <summary className="cursor-pointer text-sm font-medium">Rules</summary>
            <div className="mt-3">
              <RuleSelector
                value={rules}
                onChange={setRules}
                scope="agent"
                suggest={() =>
                  rulesApi.suggest({ scope: "agent", name, description, instructions, model })
                }
              />
            </div>
          </details>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={() => void submit()} disabled={busy || !name.trim()}>
            {busy && <Loader2 className="animate-spin" />} Create agent
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export interface SynthesisedTool {
  name: string;
  version?: string | null | undefined;
  tool_id?: string | null | undefined;
  output_schema?: Record<string, unknown> | null | undefined;
}

export function CreateToolModal({
  open,
  onOpenChange,
  purpose = "activity",
  placement,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  purpose?: "activity" | "tool";
  /** Where the new activity will sit, so its code fits between those steps. */
  placement?: Placement | null | undefined;
  onCreated: (tool: SynthesisedTool) => void;
}) {
  const noun = purpose === "activity" ? "Activity" : "Tool";
  const [task, setTask] = useState("");
  const synthesis = useSynthesisRun(purpose, {
    watching: open,
    onFinished: (run, watching) => {
      const r = (run.result ?? {}) as Record<string, unknown>;
      const name =
        typeof r["tool_name"] === "string"
          ? r["tool_name"]
          : typeof r["name"] === "string"
            ? r["name"]
            : "";
      if (run.status === "completed" && name) {
        onCreated({
          name,
          version: (r["version"] as string | null | undefined) ?? null,
          tool_id: (r["tool_id"] as string | null | undefined) ?? null,
          output_schema: (r["output_schema"] as Record<string, unknown> | null | undefined) ?? null,
        });
        if (watching) toast.success(`${noun} “${name}” ${r["reused"] ? "reused" : "created"}`);
        onOpenChange(false);
      } else if (watching) {
        toast.error(
          `${noun} “${name || task.slice(0, 40)}” was not built: ${run.error || String(r["message"] ?? run.status)}`,
        );
      }
    },
  });

  useEffect(() => {
    if (open && !synthesis.busy) {
      setTask("");
      synthesis.clear();
    }
    // Reset only when the dialog opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const run = synthesis.run;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>New {noun.toLowerCase()}</DialogTitle>
          <DialogDescription>
            Describe what it should do. It is written, tested and reviewed in the background; you
            can close this dialog and keep building.
          </DialogDescription>
        </DialogHeader>
        <Textarea
          rows={5}
          value={task}
          disabled={synthesis.busy}
          onChange={(e) => setTask(e.target.value)}
          placeholder="Fetch the current EUR→USD rate from the ECB reference feed and return it as a number"
        />
        {run && <RunProgressCard run={run} />}
        {run?.status === "completed" &&
          typeof (run.result as Record<string, unknown> | undefined)?.["tool_name"] ===
            "string" && (
            <ToolCredentialsCheck
              tools={[(run.result as Record<string, string>)["tool_name"] as string]}
            />
          )}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            {synthesis.busy ? "Continue in the background" : "Cancel"}
          </Button>
          <Button
            onClick={() =>
              void synthesis.start(task.trim(), purpose === "activity" ? (placement ?? null) : null)
            }
            disabled={synthesis.busy || task.trim().length < 8}
          >
            {synthesis.busy ? <Loader2 className="animate-spin" /> : <Sparkles />} Build{" "}
            {noun.toLowerCase()}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
