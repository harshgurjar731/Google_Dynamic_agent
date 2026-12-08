/**
 * A record or list input shown as fields instead of a JSON box, from the nested JSON Schema. The
 * form's state stays the JSON text, so validation and the payload are the same in either view.
 */
import { Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";

import { humanise } from "./fieldModel";

type Schema = Record<string, unknown>;

export function typeOf(s: Schema | undefined): string {
  const t = s?.["type"];
  return Array.isArray(t)
    ? String(t.find((x) => x !== "null") ?? "string")
    : String(t ?? (s?.["properties"] ? "object" : "string"));
}
export function propsOf(s: Schema | undefined): Record<string, Schema> {
  return (s?.["properties"] as Record<string, Schema> | undefined) ?? {};
}
export function requiredOf(s: Schema | undefined): string[] {
  return (s?.["required"] as string[] | undefined) ?? [];
}
export function itemsOf(s: Schema | undefined): Schema | undefined {
  return s?.["items"] as Schema | undefined;
}
export function blank(s: Schema | undefined): unknown {
  const t = typeOf(s);
  if (t === "object")
    return Object.fromEntries(Object.entries(propsOf(s)).map(([k, v]) => [k, blank(v)]));
  if (t === "array") return [];
  if (t === "boolean") return false;
  if (t === "number" || t === "integer") return null;
  return "";
}

function isFlat(s: Schema | undefined): boolean {
  return (
    typeOf(s) === "object" &&
    Object.values(propsOf(s)).every((p) => !["object", "array"].includes(typeOf(p)))
  );
}

/** Whether a schema is simple enough to show as fields. */
export function canStructure(s: Schema | undefined): boolean {
  if (!s) return false;
  const t = typeOf(s);
  if (t === "object")
    return (
      Object.keys(propsOf(s)).length > 0 &&
      Object.values(propsOf(s)).every(
        (p) => ["string", "number", "integer", "boolean"].includes(typeOf(p)) || canStructure(p),
      )
    );
  if (t === "array") {
    const it = itemsOf(s);
    return (
      !!it &&
      (["string", "number", "integer"].includes(typeOf(it)) || isFlat(it) || canStructure(it))
    );
  }
  return false;
}

function ScalarInput({
  schema,
  value,
  onChange,
  compact,
}: {
  schema: Schema | undefined;
  value: unknown;
  onChange: (v: unknown) => void;
  compact?: boolean;
}) {
  const t = typeOf(schema);
  const en = schema?.["enum"] as unknown[] | undefined;
  if (t === "boolean") return <Switch checked={!!value} onCheckedChange={onChange} />;
  if (en?.length)
    return (
      <select
        className="h-8 w-full rounded-md border border-input bg-background px-2 text-sm"
        value={String(value ?? "")}
        onChange={(e) => onChange(en.find((x) => String(x) === e.target.value) ?? e.target.value)}
      >
        <option value="" />
        {en.map((x) => (
          <option key={String(x)} value={String(x)}>
            {String(x)}
          </option>
        ))}
      </select>
    );
  return (
    <Input
      className={cn("h-8 text-sm", compact && "h-7 text-xs")}
      type={t === "number" || t === "integer" ? "number" : "text"}
      value={value === null || value === undefined ? "" : String(value)}
      onChange={(e) => {
        const raw = e.target.value;
        onChange(t === "number" || t === "integer" ? (raw === "" ? null : Number(raw)) : raw);
      }}
    />
  );
}

function Labelled({
  label,
  required,
  children,
}: {
  label: string;
  required?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-1">
      <Label className="text-xs">
        {label}
        {required && <span className="text-red-400"> *</span>}
      </Label>
      {children}
    </div>
  );
}

const AddButton = ({ onClick, label = "Add" }: { onClick: () => void; label?: string }) => (
  <Button type="button" size="xs" variant="outline" onClick={onClick}>
    <Plus /> {label}
  </Button>
);
const RemoveButton = ({ onClick }: { onClick: () => void }) => (
  <Button type="button" size="icon-xs" variant="ghost" onClick={onClick} aria-label="Remove">
    <Trash2 />
  </Button>
);

function ObjectFields({
  schema,
  value,
  onChange,
}: {
  schema: Schema | undefined;
  value: Record<string, unknown>;
  onChange: (v: Record<string, unknown>) => void;
}) {
  const req = requiredOf(schema);
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {Object.entries(propsOf(schema)).map(([k, p]) => (
        <div key={k} className={["object", "array"].includes(typeOf(p)) ? "sm:col-span-2" : ""}>
          <Labelled label={String(p["title"] ?? humanise(k))} required={req.includes(k)}>
            <SchemaNode
              schema={p}
              value={value[k]}
              onChange={(v) => onChange({ ...value, [k]: v })}
            />
          </Labelled>
        </div>
      ))}
    </div>
  );
}

function ArrayFields({
  schema,
  value,
  onChange,
}: {
  schema: Schema | undefined;
  value: unknown[];
  onChange: (v: unknown[]) => void;
}) {
  const it = itemsOf(schema);
  const set = (i: number, v: unknown) => onChange(value.map((x, j) => (j === i ? v : x)));
  const add = () => onChange([...value, blank(it)]);
  const remove = (i: number) => onChange(value.filter((_, j) => j !== i));
  if (isFlat(it)) {
    const cols = Object.entries(propsOf(it));
    return (
      <div className="space-y-2">
        <div className="custom-scrollbar overflow-auto rounded-lg border border-border">
          <table className="w-full text-xs">
            <thead className="bg-muted/40 text-left text-muted-foreground">
              <tr>
                {cols.map(([k, p]) => (
                  <th key={k} className="px-2 py-1.5 font-medium">
                    {String(p["title"] ?? humanise(k))}
                  </th>
                ))}
                <th className="w-8" />
              </tr>
            </thead>
            <tbody>
              {value.map((row, i) => (
                <tr key={i} className="border-t border-border">
                  {cols.map(([k, p]) => (
                    <td key={k} className="px-1 py-1">
                      <ScalarInput
                        compact
                        schema={p}
                        value={(row as Record<string, unknown>)?.[k]}
                        onChange={(v) => set(i, { ...(row as object), [k]: v })}
                      />
                    </td>
                  ))}
                  <td>
                    <RemoveButton onClick={() => remove(i)} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <AddButton onClick={add} label="Add row" />
      </div>
    );
  }
  return (
    <div className="space-y-2">
      {value.map((v, i) => (
        <div
          key={i}
          className={cn(
            "flex items-start gap-2",
            typeOf(it) === "object" && "rounded-lg border border-border p-2",
          )}
        >
          <div className="min-w-0 flex-1">
            <SchemaNode schema={it} value={v} onChange={(x) => set(i, x)} />
          </div>
          <RemoveButton onClick={() => remove(i)} />
        </div>
      ))}
      <AddButton onClick={add} />
    </div>
  );
}

export function SchemaNode({
  schema,
  value,
  onChange,
}: {
  schema: Schema | undefined;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  const t = typeOf(schema);
  if (t === "object")
    return (
      <ObjectFields
        schema={schema}
        value={(value as Record<string, unknown>) ?? {}}
        onChange={onChange}
      />
    );
  if (t === "array")
    return (
      <ArrayFields schema={schema} value={Array.isArray(value) ? value : []} onChange={onChange} />
    );
  return <ScalarInput schema={schema} value={value} onChange={onChange} />;
}

/** Edits the JSON text through fields; unparseable text shows a notice instead. */
export function StructuredInput({
  schema,
  text,
  onChange,
}: {
  schema: Schema;
  text: string;
  onChange: (text: string) => void;
}) {
  let value: unknown;
  try {
    value = text.trim() ? JSON.parse(text) : blank(schema);
  } catch {
    return (
      <p className="text-xs text-amber-400">The JSON is not valid — switch to JSON to fix it.</p>
    );
  }
  return (
    <SchemaNode
      schema={schema}
      value={value}
      onChange={(v) => onChange(JSON.stringify(v, null, 2))}
    />
  );
}
