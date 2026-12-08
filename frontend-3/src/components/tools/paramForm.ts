/**
 * Turns a tool or activity's input schema into form fields, and the form back into arguments.
 * Values are held as text while editing, so a half-typed number or JSON is never lost; they are
 * converted to the declared type only when the call is made.
 */
import type { Tool } from "@/types";

export type ParamType = "string" | "number" | "integer" | "boolean" | "enum" | "json";

export interface ParamField {
  name: string;
  type: ParamType;
  required: boolean;
  description?: string | undefined;
  options?: string[] | undefined;
  default?: unknown;
}

type Schema = Record<string, unknown>;

function isObject(v: unknown): v is Schema {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

/**
 * The JSON schema of the arguments. The spec's input_schema wins; otherwise the stored schema,
 * which is an OpenAI-style function wrapper (`{function: {parameters}}`), a bare `{parameters}`,
 * or already the object schema.
 */
export function inputSchemaOf(
  tool: Pick<Tool, "schema" | "spec" | "parameters"> | null | undefined,
): Schema {
  if (!tool) return {};
  const fromSpec = tool.spec?.input_schema;
  if (isObject(fromSpec) && isObject(fromSpec["properties"])) return fromSpec;
  const schema = tool.schema ?? tool.parameters;
  if (!isObject(schema)) return {};
  const fn = schema["function"];
  if (isObject(fn) && isObject(fn["parameters"])) return fn["parameters"];
  if (isObject(schema["parameters"])) return schema["parameters"];
  return schema;
}

function typeOf(prop: Schema): ParamType {
  if (Array.isArray(prop["enum"]) && prop["enum"].length) return "enum";
  const raw = Array.isArray(prop["type"]) ? prop["type"].find((t) => t !== "null") : prop["type"];
  if (raw === "string" || raw === "number" || raw === "integer" || raw === "boolean") return raw;
  return "json";
}

export function paramFields(schema: Schema): ParamField[] {
  const props = isObject(schema["properties"]) ? schema["properties"] : {};
  const required = new Set(Array.isArray(schema["required"]) ? schema["required"].map(String) : []);
  return Object.entries(props).map(([name, raw]) => {
    const prop = isObject(raw) ? raw : {};
    const type = typeOf(prop);
    return {
      name,
      type,
      required: required.has(name),
      description: typeof prop["description"] === "string" ? prop["description"] : undefined,
      options: type === "enum" ? (prop["enum"] as unknown[]).map(String) : undefined,
      default: prop["default"],
    };
  });
}

/** A value as the text shown in its input. */
export function toText(value: unknown, type: ParamType): string {
  if (value === undefined || value === null) return "";
  if (type === "json" || (typeof value === "object" && value !== null))
    return JSON.stringify(value, null, 2);
  return String(value);
}

/** Form text for every field: the given arguments first, then each field's default. */
export function valuesFrom(
  fields: ParamField[],
  args?: Record<string, unknown> | null,
): Record<string, string> {
  const out: Record<string, string> = {};
  for (const f of fields) {
    const v = args && f.name in args ? args[f.name] : f.default;
    out[f.name] = toText(v, f.type);
  }
  return out;
}

/**
 * The arguments to send. Empty optional fields are left out; a value that does not parse as its
 * declared type is an error naming the field.
 */
export function toArguments(
  fields: ParamField[],
  values: Record<string, string>,
): { args: Record<string, unknown>; errors: Record<string, string> } {
  const args: Record<string, unknown> = {};
  const errors: Record<string, string> = {};
  for (const f of fields) {
    const text = (values[f.name] ?? "").trim();
    if (!text) {
      if (f.required && f.type !== "boolean") errors[f.name] = "Required";
      else if (f.required) args[f.name] = false;
      continue;
    }
    switch (f.type) {
      case "number":
      case "integer": {
        const n = Number(text);
        if (!Number.isFinite(n)) errors[f.name] = "Not a number";
        else if (f.type === "integer" && !Number.isInteger(n))
          errors[f.name] = "Not a whole number";
        else args[f.name] = n;
        break;
      }
      case "boolean":
        args[f.name] = text === "true";
        break;
      case "json":
        try {
          args[f.name] = JSON.parse(text);
        } catch {
          errors[f.name] = "Not valid JSON";
        }
        break;
      default:
        args[f.name] = values[f.name] ?? "";
    }
  }
  return { args, errors };
}
