/**
 * The builder's side inspector for the selected step: its id, type, config, arguments, output
 * schema and links, plus auto-wiring of an activity's arguments. JSON fields only commit a value
 * upstream once it parses, so a half-typed object never reaches the definition.
 */
import { useEffect, useState, type ReactNode } from "react";
import { Loader2, Trash2, Wand2, X } from "lucide-react";
import { toast } from "sonner";

import { workflowsApi } from "@/api";
import { errorMessage } from "@/api/client";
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
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import type {
  BuilderCatalog,
  StepType,
  ValidationIssue,
  WorkflowDefinition,
  WorkflowStep,
} from "@/types";

import { STEP_TYPES } from "./builderModel";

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

/** A JSON object editor that only commits a parseable object upstream. */
function JsonField({
  label,
  value,
  onChange,
  rows = 5,
  hint,
}: {
  label: string;
  value: unknown;
  onChange: (v: Record<string, unknown> | null) => void;
  rows?: number;
  hint?: ReactNode;
}) {
  const external = value == null ? "" : JSON.stringify(value, null, 2);
  const [text, setText] = useState(external);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setText(external);
    setError(null);
  }, [external]);
  const commit = (t: string) => {
    setText(t);
    if (!t.trim()) {
      setError(null);
      onChange(null);
      return;
    }
    try {
      const v = JSON.parse(t) as unknown;
      if (!v || typeof v !== "object" || Array.isArray(v)) {
        setError("Must be a JSON object.");
        return;
      }
      setError(null);
      onChange(v as Record<string, unknown>);
    } catch {
      setError("Not valid JSON yet.");
    }
  };
  return (
    <Field label={label} hint={error ? <span className="text-amber-300">{error}</span> : hint}>
      <Textarea
        rows={rows}
        value={text}
        spellCheck={false}
        className={cn("font-mono text-[11px]", error && "border-amber-500/60")}
        onChange={(e) => commit(e.target.value)}
      />
    </Field>
  );
}

function OutputSchemaField({
  value,
  onChange,
}: {
  value: unknown;
  onChange: (v: Record<string, unknown> | null) => void;
}) {
  return (
    <JsonField
      label="Output schema"
      value={value}
      onChange={onChange}
      rows={4}
      hint="Optional JSON Schema; the agent then answers with structured output that later steps can read field by field."
    />
  );
}

function AutoWireArguments({
  definition,
  step,
  onWired,
}: {
  definition: WorkflowDefinition;
  step: WorkflowStep;
  onWired: (args: Record<string, unknown>) => void;
}) {
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    try {
      const r = await workflowsApi.wireArguments(definition, step.id);
      onWired(r.arguments);
      const n = Object.keys(r.arguments).length;
      if (r.missing.length) toast.warning(`Wired ${n}; still open: ${r.missing.join(", ")}`);
      else toast.success(`Wired ${n} argument(s)`);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Button variant="outline" size="sm" onClick={() => void run()} disabled={busy}>
      {busy ? <Loader2 className="animate-spin" /> : <Wand2 />} Auto-wire arguments
    </Button>
  );
}

const str = (v: unknown) => (typeof v === "string" ? v : v == null ? "" : String(v));

export function StepInspector({
  definition,
  step,
  catalog,
  issues = [],
  onChange,
  onRename,
  onDelete,
  onClose,
}: {
  definition: WorkflowDefinition;
  step: WorkflowStep;
  catalog: BuilderCatalog | null | undefined;
  issues?: ValidationIssue[];
  onChange: (next: WorkflowStep) => void;
  /** Renames the step; the builder follows every reference (edges, branches, entry step). */
  onRename: (from: string, to: string) => void;
  onDelete: () => void;
  onClose: () => void;
}) {
  const [id, setId] = useState(step.id);
  useEffect(() => setId(step.id), [step.id]);
  const cfg = step.config;
  const setCfg = (key: string, value: unknown) => {
    const next = { ...cfg };
    if (value === null || value === undefined || value === "") delete next[key];
    else next[key] = value;
    onChange({ ...step, config: next });
  };
  const others = definition.steps.filter((s) => s.id !== step.id).map((s) => s.id);
  const stepIssues = issues.filter((i) => (i as { step_id?: string | null }).step_id === step.id);

  const commitRename = () => {
    const to = id.trim();
    if (!to || to === step.id) return setId(step.id);
    if (!/^[a-z][a-z0-9_]*$/.test(to)) {
      toast.error("Use lower-case letters, digits and underscores, starting with a letter.");
      return setId(step.id);
    }
    if (others.includes(to)) {
      toast.error(`A step named ${to} already exists.`);
      return setId(step.id);
    }
    onRename(step.id, to);
  };

  const stepSelect = (key: string, label: string) => (
    <Field label={label}>
      <Select
        value={str(cfg[key]) || "__none"}
        onValueChange={(v) => setCfg(key, v === "__none" ? null : v)}
      >
        <SelectTrigger className="h-8 text-xs">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="__none">— none —</SelectItem>
          {others.map((o) => (
            <SelectItem key={o} value={o}>
              {o}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b border-border px-3 py-2">
        <p className="text-sm font-semibold">Step</p>
        <div className="flex gap-1">
          <Button
            variant="ghost"
            size="icon"
            className="h-7 w-7"
            onClick={onDelete}
            aria-label="Delete the step"
          >
            <Trash2 />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            className="h-7 w-7"
            onClick={onClose}
            aria-label="Close the inspector"
          >
            <X />
          </Button>
        </div>
      </div>
      <div className="custom-scrollbar flex-1 space-y-4 overflow-y-auto p-3">
        {stepIssues.length > 0 && (
          <ul className="space-y-1">
            {stepIssues.map((i, n) => (
              <li
                key={n}
                className={cn(
                  "rounded-md px-2 py-1 text-[11px]",
                  i.severity === "error"
                    ? "bg-red-500/10 text-red-300"
                    : "bg-amber-500/10 text-amber-200",
                )}
              >
                {i.message}
              </li>
            ))}
          </ul>
        )}
        <Field label="Step id" hint="Renaming updates every edge, branch and the entry step.">
          <Input
            value={id}
            className="h-8 font-mono text-xs"
            onChange={(e) => setId(e.target.value)}
            onBlur={commitRename}
            onKeyDown={(e) => {
              if (e.key === "Enter") commitRename();
            }}
          />
        </Field>
        <Field label="Type">
          <Select
            value={step.type}
            onValueChange={(v) => onChange({ ...step, type: v as StepType, config: {} })}
          >
            <SelectTrigger className="h-8 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {STEP_TYPES.map((t) => (
                <SelectItem key={t} value={t}>
                  {t.replace("_", " ")}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <Field label="Description">
          <Textarea
            rows={2}
            value={step.description ?? ""}
            onChange={(e) => onChange({ ...step, description: e.target.value || null })}
          />
        </Field>

        {step.type === "agent" && (
          <>
            <Field label="Agent">
              <Select
                value={str(cfg["agent_id"])}
                onValueChange={(v) => {
                  const a = catalog?.agents.find((x) => x.id === v);
                  onChange({ ...step, config: { ...cfg, agent_id: v, agent_name: a?.name ?? v } });
                }}
              >
                <SelectTrigger className="h-8 text-xs">
                  <SelectValue placeholder="Choose an agent" />
                </SelectTrigger>
                <SelectContent>
                  {(catalog?.agents ?? []).map((a) => (
                    <SelectItem key={a.id} value={a.id}>
                      {a.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field
              label="Query template"
              hint="Use {{input.field}} and {{steps.<id>.output}} to pass data in."
            >
              <Textarea
                rows={5}
                value={str(cfg["query_template"])}
                className="font-mono text-[11px]"
                onChange={(e) => setCfg("query_template", e.target.value)}
              />
            </Field>
            <OutputSchemaField
              value={cfg["output_schema"]}
              onChange={(v) => setCfg("output_schema", v)}
            />
          </>
        )}

        {step.type === "tool" && (
          <>
            <Field label="Activity">
              <Select value={str(cfg["tool_name"])} onValueChange={(v) => setCfg("tool_name", v)}>
                <SelectTrigger className="h-8 text-xs">
                  <SelectValue placeholder="Choose an activity" />
                </SelectTrigger>
                <SelectContent>
                  {(catalog?.activities ?? []).map((t) => (
                    <SelectItem key={t.name} value={t.name}>
                      {t.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <JsonField
              label="Arguments"
              value={cfg["arguments"] ?? {}}
              onChange={(v) => setCfg("arguments", v ?? {})}
              rows={6}
            />
            <AutoWireArguments
              definition={definition}
              step={step}
              onWired={(args) => onChange({ ...step, config: { ...cfg, arguments: args } })}
            />
          </>
        )}

        {step.type === "connector" && (
          <>
            <Field label="Connector">
              <Select
                value={str(cfg["connector_id"])}
                onValueChange={(v) => {
                  const c = catalog?.connectors.find((x) => x.id === v);
                  onChange({
                    ...step,
                    config: { ...cfg, connector_id: v, connector_name: c?.name ?? v },
                  });
                }}
              >
                <SelectTrigger className="h-8 text-xs">
                  <SelectValue placeholder="Choose a connector" />
                </SelectTrigger>
                <SelectContent>
                  {(catalog?.connectors ?? []).map((c) => (
                    <SelectItem key={c.id} value={c.id}>
                      {c.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field label="Tool">
              <Input
                value={str(cfg["tool_name"])}
                className="h-8 font-mono text-xs"
                onChange={(e) => setCfg("tool_name", e.target.value)}
              />
            </Field>
            <JsonField
              label="Arguments template"
              value={cfg["arguments_template"] ?? {}}
              onChange={(v) => setCfg("arguments_template", v ?? {})}
            />
          </>
        )}

        {step.type === "condition" && (
          <>
            <Field
              label="Expression"
              hint="A Python expression over input and steps, e.g. steps.score.output.value > 0.5"
            >
              <Input
                value={str(cfg["expression"])}
                className="h-8 font-mono text-xs"
                onChange={(e) => setCfg("expression", e.target.value)}
              />
            </Field>
            {stepSelect("true_step", "When true")}
            {stepSelect("false_step", "When false")}
          </>
        )}

        {step.type === "transform" && (
          <Field
            label="Transform code"
            hint="Sandboxed Python over the workflow variables; what it returns becomes the step output."
          >
            <Textarea
              rows={8}
              value={str(cfg["transform_code"])}
              spellCheck={false}
              className="font-mono text-[11px]"
              onChange={(e) => setCfg("transform_code", e.target.value)}
            />
          </Field>
        )}

        {step.type === "human_review" && (
          <>
            <Field label="Title">
              <Input
                value={str(cfg["title"])}
                className="h-8 text-xs"
                onChange={(e) => setCfg("title", e.target.value)}
              />
            </Field>
            <Field label="Instructions">
              <Textarea
                rows={3}
                value={str(cfg["instructions"])}
                onChange={(e) => setCfg("instructions", e.target.value)}
              />
            </Field>
            <Field label="Reviewer role">
              <Input
                value={str(cfg["reviewer_role"])}
                className="h-8 text-xs"
                onChange={(e) => setCfg("reviewer_role", e.target.value)}
              />
            </Field>
            <Field label="SLA (seconds)">
              <Input
                type="number"
                min={60}
                value={str(cfg["sla_seconds"])}
                className="h-8 text-xs"
                onChange={(e) =>
                  setCfg("sla_seconds", e.target.value ? Number(e.target.value) : null)
                }
              />
            </Field>
            <Field label="On timeout">
              <Select
                value={str(cfg["on_timeout"]) || "fail"}
                onValueChange={(v) => setCfg("on_timeout", v)}
              >
                <SelectTrigger className="h-8 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="fail">Fail the step</SelectItem>
                  <SelectItem value="approve">Approve automatically</SelectItem>
                  <SelectItem value="escalate">Escalate and fail</SelectItem>
                </SelectContent>
              </Select>
            </Field>
            {stepSelect("review_of", "Reviews the output of")}
          </>
        )}

        <Field label="Next steps" hint="Drag between handles on the canvas to link steps.">
          <div className="flex flex-wrap gap-1">
            {step.next_steps.length ? (
              step.next_steps.map((n) => (
                <span
                  key={n}
                  className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-px font-mono text-[11px]"
                >
                  {n}
                  <button
                    type="button"
                    aria-label={`Unlink ${n}`}
                    onClick={() =>
                      onChange({ ...step, next_steps: step.next_steps.filter((x) => x !== n) })
                    }
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))
            ) : (
              <span className="text-[11px] text-muted-foreground">
                None — this step ends the workflow.
              </span>
            )}
          </div>
        </Field>
      </div>
    </div>
  );
}
