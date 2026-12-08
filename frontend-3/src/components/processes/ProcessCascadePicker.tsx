/**
 * Industry › Domain › Subdomain › Process › Subprocess: the ontology cascade extended by the two
 * process levels. Picks a stored process document on the orchestration pages, and files an upload
 * under a process.
 */
import { useEffect, useState } from "react";

import type { ProcessConcept, ProcessTree } from "@/api/processes";

export interface ProcessIndex {
  byId: Map<string, ProcessConcept>;
  children: Map<string | null, ProcessConcept[]>;
  parentOf: (c: ProcessConcept) => string | null;
}

/** Domain concepts nest by parent; a top-level process hangs under its domain (`domain_id`). */
export function indexTree(tree: ProcessTree | null | undefined): ProcessIndex {
  const all = [...(tree?.domains ?? []), ...(tree?.processes ?? [])];
  const byId = new Map(all.map((c) => [c.id, c]));
  const parentOf = (c: ProcessConcept): string | null => {
    if (c.parent_id && byId.has(c.parent_id)) return c.parent_id;
    if (c.scheme_id === "process" && c.domain_id && byId.has(c.domain_id)) return c.domain_id;
    return null;
  };
  const children = new Map<string | null, ProcessConcept[]>();
  for (const c of all) {
    const p = parentOf(c);
    children.set(p, [...(children.get(p) ?? []), c]);
  }
  for (const list of children.values()) list.sort((a, b) => a.label.localeCompare(b.label));
  return { byId, children, parentOf };
}

const LEVELS = ["Industry", "Domain", "Subdomain", "Process", "Subprocess"];

export function ProcessCascadePicker({
  index,
  value,
  onChange,
  processesOnly,
}: {
  index: ProcessIndex;
  value: string | null;
  onChange: (id: string | null) => void;
  /** Only a process or subprocess counts as a value (filing a document). */
  processesOnly?: boolean | undefined;
}) {
  // Browsing can stop on a domain level even when only a process counts as the value.
  const [browse, setBrowse] = useState<string | null>(value);
  useEffect(() => {
    if (value) setBrowse(value);
  }, [value]);
  const path: string[] = [];
  let cur = browse ? index.byId.get(browse) : undefined;
  while (cur) {
    path.unshift(cur.id);
    const p = index.parentOf(cur);
    cur = p ? index.byId.get(p) : undefined;
  }
  const pick = (id: string | null) => {
    setBrowse(id);
    const c = id ? index.byId.get(id) : undefined;
    onChange(processesOnly ? (c?.scheme_id === "process" ? id : null) : id);
  };
  const selects: Array<{
    label: string;
    options: ProcessConcept[];
    current: string;
    parent: string | null;
  }> = [];
  let parent: string | null = null;
  for (let i = 0; i < LEVELS.length; i++) {
    const options = index.children.get(parent) ?? [];
    if (!options.length) break;
    selects.push({ label: LEVELS[i]!, options, current: path[i] ?? "", parent });
    if (!path[i]) break;
    parent = path[i]!;
  }
  return (
    <div className="flex flex-wrap gap-2">
      {selects.map((s) => (
        <select
          key={s.label}
          aria-label={s.label}
          className="h-8 rounded-md border border-input bg-background px-2 text-sm"
          value={s.current}
          onChange={(e) => pick(e.target.value || s.parent)}
        >
          <option value="">{`Any ${s.label.toLowerCase()}`}</option>
          {s.options.map((o) => (
            <option key={o.id} value={o.id}>
              {o.label}
            </option>
          ))}
        </select>
      ))}
    </div>
  );
}
