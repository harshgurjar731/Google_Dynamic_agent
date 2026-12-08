/**
 * The run form for a workflow, built from what it needs. Every input gets the control its type
 * and meaning call for, is checked as it is filled in, and says which steps read it. Opens with
 * the workflow's example run, offers the last run's input, and surfaces undeclared entry inputs
 * (a run without them would fail on its first step). The form is keyed on what it is built from,
 * so a refetch returning the same definition never resets what the user typed.
 */
import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Braces, History, ListChecks, Loader2, Play, Sparkles, X } from "lucide-react";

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
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import type { WorkflowDefinition } from "@/types";

import { DocumentInput } from "./DocumentInput";
import {
  buildPayload,
  examplePayload,
  initialValue,
  resolveFields,
  validate,
  valuesFromPayload,
  wrappedCollection,
  type FieldValue,
  type ResolvedField,
} from "./fieldModel";
import { canStructure, StructuredInput } from "./StructuredInput";

const LAST_KEY = (name: string) => `run-input:${name}`;

function readLast(name: string): Record<string, unknown> | null {
  try {
    const raw = window.localStorage.getItem(LAST_KEY(name));
    return raw ? (JSON.parse(raw) as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

function writeLast(name: string, payload: Record<string, unknown>) {
  try {
    window.localStorage.setItem(LAST_KEY(name), JSON.stringify(payload));
  } catch {
    /* ignore */
  }
}

export function wrappedIn(f: ResolvedField): string | null {
  return wrappedCollection(f.schema)?.key ?? null;
}

function WrappedHint({ field }: { field: ResolvedField }) {
  const key = wrappedIn(field);
  if (!key) return null;
  return <p className="text-[11px] text-muted-foreground">Sent as {`{ "${key}": [ … ] }`}.</p>;
}

function Adorned({
  prefix,
  suffix,
  children,
}: {
  prefix?: string | undefined;
  suffix?: string | undefined;
  children: ReactNode;
}) {
  return (
    <div className="relative">
      {prefix && (
        <span className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-xs text-muted-foreground">
          {prefix}
        </span>
      )}
      {children}
      {suffix && (
        <span className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-xs text-muted-foreground">
          {suffix}
        </span>
      )}
    </div>
  );
}

function ListInput({
  value,
  onChange,
  numeric,
}: {
  value: Array<string | number>;
  onChange: (v: Array<string | number>) => void;
  numeric: boolean;
}) {
  const [draft, setDraft] = useState("");
  const add = () => {
    const parts = draft
      .split(/[,\n]/)
      .map((x) => x.trim())
      .filter(Boolean);
    if (!parts.length) return;
    onChange([...value, ...parts.map((p) => (numeric ? Number(p) : p))]);
    setDraft("");
  };
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap gap-1">
        {value.map((v, i) => (
          <span
            key={i}
            className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/40 py-0.5 pr-1 pl-2 text-xs"
          >
            {String(v)}
            <button
              type="button"
              onClick={() => onChange(value.filter((_, j) => j !== i))}
              aria-label="Remove"
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
      </div>
      <Input
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === ",") {
            e.preventDefault();
            add();
          }
        }}
        onBlur={add}
        placeholder="Type and press Enter"
        className="h-8 text-sm"
      />
    </div>
  );
}

function FieldControl({
  workflowName,
  field,
  value,
  onChange,
}: {
  workflowName: string;
  field: ResolvedField;
  value: FieldValue;
  onChange: (v: FieldValue) => void;
}) {
  const [structured, setStructured] = useState(true);
  const str = typeof value === "string" ? value : value == null ? "" : String(value);
  const id = `in-${field.name}`;
  switch (field.control) {
    case "file":
      return (
        <DocumentInput
          workflowName={workflowName}
          field={field.field}
          value={value}
          onChange={onChange}
        />
      );
    case "boolean":
      return <Switch id={id} checked={!!value} onCheckedChange={onChange} />;
    case "select":
      return (
        <Select value={str} onValueChange={onChange}>
          <SelectTrigger id={id} className="h-9">
            <SelectValue placeholder="Choose…" />
          </SelectTrigger>
          <SelectContent>
            {(field.options ?? []).map((o) => (
              <SelectItem key={String(o)} value={String(o)}>
                {String(o)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      );
    case "textarea":
      return <Textarea id={id} value={str} onChange={(e) => onChange(e.target.value)} rows={4} />;
    case "chips":
      return (
        <ListInput
          value={Array.isArray(value) ? (value as Array<string | number>) : []}
          onChange={onChange}
          numeric={field.itemType === "number" || field.itemType === "integer"}
        />
      );
    case "json": {
      const schema = (field.schema ??
        (field.field["items"] ? { type: "array", items: field.field["items"] } : undefined)) as
        Record<string, unknown> | undefined;
      const can = !!schema && canStructure(schema);
      return (
        <div className="space-y-1.5">
          {can && (
            <div className="flex gap-1">
              <Button
                type="button"
                size="xs"
                variant={structured ? "secondary" : "ghost"}
                onClick={() => setStructured(true)}
              >
                <ListChecks /> Fields
              </Button>
              <Button
                type="button"
                size="xs"
                variant={!structured ? "secondary" : "ghost"}
                onClick={() => setStructured(false)}
              >
                <Braces /> JSON
              </Button>
            </div>
          )}
          {can && structured ? (
            <StructuredInput schema={schema!} text={str} onChange={onChange} />
          ) : (
            <Textarea
              id={id}
              value={str}
              onChange={(e) => onChange(e.target.value)}
              rows={6}
              className="font-mono text-xs"
            />
          )}
          <WrappedHint field={field} />
        </div>
      );
    }
    case "money":
      return (
        <Adorned prefix={field.currency ?? "$"}>
          <Input
            id={id}
            inputMode="decimal"
            value={str}
            onChange={(e) => onChange(e.target.value)}
            className="pl-10"
          />
        </Adorned>
      );
    case "percent":
      return (
        <Adorned suffix="%">
          <Input
            id={id}
            inputMode="decimal"
            value={str}
            onChange={(e) => onChange(e.target.value)}
            className="pr-7"
          />
        </Adorned>
      );
    case "number":
    case "integer":
      return (
        <Adorned suffix={field.unit}>
          <Input
            id={id}
            type="number"
            step={field.control === "integer" ? 1 : "any"}
            value={str}
            onChange={(e) => onChange(e.target.value)}
            min={field.min}
            max={field.max}
          />
        </Adorned>
      );
    case "date":
      return (
        <Input
          id={id}
          type="date"
          value={str}
          onChange={(e) => onChange(e.target.value)}
          className="w-48"
        />
      );
    case "datetime":
      return (
        <Input
          id={id}
          type="datetime-local"
          value={str.slice(0, 16)}
          onChange={(e) => onChange(e.target.value)}
          className="w-60"
        />
      );
    case "email":
      return <Input id={id} type="email" value={str} onChange={(e) => onChange(e.target.value)} />;
    case "url":
      return (
        <Input
          id={id}
          type="url"
          value={str}
          onChange={(e) => onChange(e.target.value)}
          placeholder="https://"
        />
      );
    default:
      return <Input id={id} value={str} onChange={(e) => onChange(e.target.value)} />;
  }
}

function FieldRow({
  workflowName,
  field,
  value,
  error,
  touched,
  onChange,
}: {
  workflowName: string;
  field: ResolvedField;
  value: FieldValue;
  error: string | null;
  touched: boolean;
  onChange: (v: FieldValue) => void;
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <Label htmlFor={`in-${field.name}`} className="text-sm">
          {field.label}
          {field.required && <span className="text-red-400"> *</span>}
        </Label>
        <span className="font-mono text-[10px] text-muted-foreground">{field.name}</span>
        {field.undeclared && (
          <span className="rounded bg-amber-500/15 px-1 text-[10px] text-amber-300">
            not declared — read by the first step
          </span>
        )}
      </div>
      {field.description && !field.undeclared && (
        <p className="text-xs text-muted-foreground">{field.description}</p>
      )}
      <FieldControl workflowName={workflowName} field={field} value={value} onChange={onChange} />
      {touched && error && <p className="text-xs text-red-400">{error}</p>}
      {field.readers && field.readers.length > 0 && (
        <p className="text-[10px] text-muted-foreground">Read by {field.readers.join(", ")}</p>
      )}
    </div>
  );
}

export function WorkflowRunForm({
  definition,
  onSubmit,
  submitting = false,
  submitLabel = "Run workflow",
  disabled = false,
  footer,
}: {
  definition: WorkflowDefinition;
  onSubmit: (payload: Record<string, unknown>) => void;
  submitting?: boolean;
  submitLabel?: string;
  disabled?: boolean;
  footer?: ReactNode;
}) {
  const fields = useMemo(() => resolveFields(definition), [definition]);
  const key = useMemo(
    () =>
      JSON.stringify([definition.name, definition.input_schema ?? [], fields.map((f) => f.name)]),
    [definition.name, definition.input_schema, fields],
  );
  const example = useMemo(
    () => examplePayload(fields, definition.variables),
    [fields, definition.variables],
  );
  const [mode, setMode] = useState<"form" | "json">("form");
  const [values, setValues] = useState<Record<string, FieldValue>>({});
  const [json, setJson] = useState("{}");
  const [touched, setTouched] = useState<Set<string>>(new Set());
  const [last, setLast] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    const init: Record<string, FieldValue> = Object.keys(example).length
      ? valuesFromPayload(fields, example)
      : Object.fromEntries(fields.map((f) => [f.name, initialValue(f)]));
    setValues(init);
    setJson(JSON.stringify(Object.keys(example).length ? example : {}, null, 2));
    setTouched(new Set());
    setLast(readLast(definition.name));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const errors = useMemo(
    () => Object.fromEntries(fields.map((f) => [f.name, validate(f, values[f.name])])),
    [fields, values],
  );
  const hasErrors = Object.values(errors).some(Boolean);
  let jsonError: string | null = null;
  if (mode === "json") {
    try {
      const v = JSON.parse(json) as unknown;
      if (!v || typeof v !== "object" || Array.isArray(v))
        jsonError = "The input must be a JSON object";
    } catch {
      jsonError = "Not valid JSON";
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (mode === "json") {
      if (jsonError) return;
      const payload = JSON.parse(json) as Record<string, unknown>;
      writeLast(definition.name, payload);
      onSubmit(payload);
      return;
    }
    setTouched(new Set(fields.map((f) => f.name)));
    if (hasErrors) return;
    const payload = buildPayload(fields, values);
    writeLast(definition.name, payload);
    onSubmit(payload);
  };

  const switchMode = (m: "form" | "json") => {
    if (m === mode) return;
    if (m === "json") {
      try {
        setJson(JSON.stringify(buildPayload(fields, values), null, 2));
      } catch {
        /* keep the old text */
      }
    } else {
      try {
        setValues(valuesFromPayload(fields, JSON.parse(json) as Record<string, unknown>));
      } catch {
        /* keep the old values */
      }
    }
    setMode(m);
  };

  const useLast = () => {
    if (!last) return;
    setValues(valuesFromPayload(fields, last));
    setJson(JSON.stringify(last, null, 2));
  };

  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="flex flex-wrap items-center gap-1.5">
        <Button
          type="button"
          size="xs"
          variant={mode === "form" ? "secondary" : "ghost"}
          onClick={() => switchMode("form")}
        >
          <ListChecks /> Form
        </Button>
        <Button
          type="button"
          size="xs"
          variant={mode === "json" ? "secondary" : "ghost"}
          onClick={() => switchMode("json")}
        >
          <Braces /> JSON
        </Button>
        <span className="ml-auto flex gap-1.5">
          {Object.keys(example).length > 0 && (
            <Button
              type="button"
              size="xs"
              variant="ghost"
              onClick={() => (
                setValues(valuesFromPayload(fields, example)),
                setJson(JSON.stringify(example, null, 2))
              )}
            >
              <Sparkles /> Example
            </Button>
          )}
          {last && (
            <Button type="button" size="xs" variant="ghost" onClick={useLast}>
              <History /> Last input
            </Button>
          )}
        </span>
      </div>
      {mode === "json" ? (
        <div className="space-y-1">
          <Textarea
            value={json}
            onChange={(e) => setJson(e.target.value)}
            rows={12}
            className="font-mono text-xs"
          />
          {jsonError && <p className="text-xs text-red-400">{jsonError}</p>}
        </div>
      ) : fields.length ? (
        <div className="space-y-4">
          {fields.map((f) => (
            <FieldRow
              key={f.name}
              workflowName={definition.name}
              field={f}
              value={values[f.name]}
              error={errors[f.name] ?? null}
              touched={touched.has(f.name)}
              onChange={(v) => {
                setValues((s) => ({ ...s, [f.name]: v }));
                setTouched((t) => new Set(t).add(f.name));
              }}
            />
          ))}
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">This workflow takes no input.</p>
      )}
      <div
        className={cn(
          "flex flex-wrap items-center gap-2",
          footer ? "justify-between" : "justify-end",
        )}
      >
        {footer}
        <Button type="submit" disabled={submitting || disabled || (mode === "json" && !!jsonError)}>
          {submitting ? <Loader2 className="animate-spin" /> : <Play />} {submitLabel}
        </Button>
      </div>
    </form>
  );
}
