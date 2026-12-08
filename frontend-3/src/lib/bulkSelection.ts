/** Selection state and bulk delete for list pages. Selection follows what the page shows. */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useQueryClient, type QueryKey } from "@tanstack/react-query";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";

export function plural(noun: string, n: number): string {
  if (n === 1) return noun;
  if (/(s|x|ch|sh)$/.test(noun)) return `${noun}es`;
  if (/[^aeiou]y$/.test(noun)) return `${noun.slice(0, -1)}ies`;
  return `${noun}s`;
}

export interface BulkSelection<T> {
  selected: Set<string>;
  selectable: T[];
  isSelected: (id: string) => boolean;
  canSelect: (item: T) => boolean;
  toggle: (id: string) => void;
  toggleAll: () => void;
  clear: () => void;
  count: number;
  allSelected: boolean;
  someSelected: boolean;
  labelOf: (id: string) => string;
  enabled: boolean;
}

export function useBulkSelection<T>(
  items: readonly T[],
  getId: (item: T) => string,
  isSelectable: (item: T) => boolean = () => true,
  getLabel: (item: T) => string = getId,
  enabled = true,
): BulkSelection<T> {
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const selectable = useMemo(
    () => (enabled ? items.filter(isSelectable) : []),
    [items, isSelectable, enabled],
  );
  const visibleIds = useMemo(() => new Set(selectable.map(getId)), [selectable, getId]);

  // Drop ids that left the page, so a bulk delete never removes something off-screen.
  useEffect(() => {
    setSelected((prev) => {
      let changed = false;
      const next = new Set<string>();
      prev.forEach((id) => {
        if (visibleIds.has(id)) next.add(id);
        else changed = true;
      });
      return changed ? next : prev;
    });
  }, [visibleIds]);

  const toggle = useCallback((id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const allSelected = selectable.length > 0 && selectable.every((i) => selected.has(getId(i)));
  const toggleAll = useCallback(() => {
    setSelected(allSelected ? new Set() : new Set(selectable.map(getId)));
  }, [allSelected, selectable, getId]);
  const clear = useCallback(() => setSelected(new Set()), []);
  const labels = useMemo(
    () => new Map(items.map((i) => [getId(i), getLabel(i)])),
    [items, getId, getLabel],
  );

  return {
    selected,
    selectable,
    isSelected: (id) => selected.has(id),
    canSelect: (item) => enabled && isSelectable(item),
    toggle,
    toggleAll,
    clear,
    count: selected.size,
    allSelected,
    someSelected: selected.size > 0 && !allSelected,
    labelOf: (id) => labels.get(id) ?? id,
    enabled,
  };
}

export interface BulkResult {
  succeeded: string[];
  failed: Array<{ id: string; error: string }>;
}

function replyError(reply: unknown): string | null {
  if (reply && typeof reply === "object") {
    const r = reply as Record<string, unknown>;
    if (r["error"]) return String(r["error"]);
    if (r["status"] === "error") return String(r["message"] ?? r["detail"] ?? "error");
  }
  return null;
}

/** Runs deletes with limited concurrency. Never throws. */
export async function runBulk(
  ids: string[],
  deleteOne: (id: string) => Promise<unknown>,
  concurrency = 4,
): Promise<BulkResult> {
  const result: BulkResult = { succeeded: [], failed: [] };
  let cursor = 0;
  async function worker() {
    while (cursor < ids.length) {
      const id = ids[cursor++] as string;
      try {
        const reply = await deleteOne(id);
        const err = replyError(reply);
        if (err) result.failed.push({ id, error: err });
        else result.succeeded.push(id);
      } catch (e) {
        result.failed.push({ id, error: errorMessage(e) });
      }
    }
  }
  await Promise.all(Array.from({ length: Math.max(1, Math.min(concurrency, ids.length)) }, worker));
  return result;
}

export function useBulkDelete<T>({
  noun,
  deleteOne,
  invalidate,
  selection,
  onDone,
}: {
  noun: string;
  deleteOne: (id: string) => Promise<unknown>;
  invalidate: QueryKey[];
  selection: BulkSelection<T>;
  onDone?: ((r: BulkResult) => void) | undefined;
}) {
  const qc = useQueryClient();
  const [running, setRunning] = useState(false);
  const run = useCallback(async () => {
    const ids = Array.from(selection.selected);
    if (!ids.length) return;
    setRunning(true);
    try {
      const r = await runBulk(ids, deleteOne);
      if (r.succeeded.length)
        toast.success(`Deleted ${r.succeeded.length} ${plural(noun, r.succeeded.length)}.`);
      const first = r.failed[0];
      if (first) {
        toast.error(
          `${r.failed.length} ${plural(noun, r.failed.length)} could not be deleted — ${selection.labelOf(first.id)}: ${first.error}`,
        );
      }
      await Promise.all(invalidate.map((k) => qc.invalidateQueries({ queryKey: k })));
      selection.clear();
      onDone?.(r);
    } finally {
      setRunning(false);
    }
  }, [selection, deleteOne, noun, invalidate, qc, onDone]);
  return { run, running };
}
