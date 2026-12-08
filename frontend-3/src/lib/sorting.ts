/** List sorting shared by every page: named options, the remembered choice per page, comparators. */
import { useCallback, useEffect, useState } from "react";

import { parseServerTime } from "@/lib/status";

export interface SortOption<T> {
  key: string;
  label: string;
  compare: (a: T, b: T) => number;
}

type Dir = "asc" | "desc";

/** Newest first by default; undated items sink. */
export function byDate<T>(
  get: (item: T) => string | number | Date | null | undefined,
  dir: Dir = "desc",
) {
  return (a: T, b: T): number => {
    const ta = toTime(get(a));
    const tb = toTime(get(b));
    const na = Number.isNaN(ta);
    const nb = Number.isNaN(tb);
    if (na && nb) return 0;
    if (na) return 1;
    if (nb) return -1;
    return dir === "desc" ? tb - ta : ta - tb;
  };
}

function toTime(v: string | number | Date | null | undefined): number {
  if (v === null || v === undefined || v === "") return NaN;
  if (v instanceof Date) return v.getTime();
  if (typeof v === "number") return v;
  return parseServerTime(v);
}

export function byText<T>(get: (item: T) => string | null | undefined, dir: Dir = "asc") {
  return (a: T, b: T): number => {
    const r = (get(a) ?? "").localeCompare(get(b) ?? "", undefined, {
      sensitivity: "base",
      numeric: true,
    });
    return dir === "asc" ? r : -r;
  };
}

export function byNumber<T>(get: (item: T) => number | null | undefined, dir: Dir = "desc") {
  return (a: T, b: T): number => {
    const r = (get(a) ?? 0) - (get(b) ?? 0);
    return dir === "asc" ? r : -r;
  };
}

export function standardSorts<T>(
  name: (item: T) => string | null | undefined,
  created: (item: T) => string | number | Date | null | undefined,
): SortOption<T>[] {
  return [
    { key: "newest", label: "Newest first", compare: byDate(created, "desc") },
    { key: "oldest", label: "Oldest first", compare: byDate(created, "asc") },
    { key: "name-asc", label: "Name A–Z", compare: byText(name, "asc") },
    { key: "name-desc", label: "Name Z–A", compare: byText(name, "desc") },
  ];
}

/** A stable sort: ties keep the server's order. */
export function applySort<T>(items: readonly T[], options: SortOption<T>[], key: string): T[] {
  const opt = options.find((o) => o.key === key) ?? options[0];
  if (!opt) return [...items];
  return items
    .map((item, index) => ({ item, index }))
    .sort((a, b) => opt.compare(a.item, b.item) || a.index - b.index)
    .map((x) => x.item);
}

export function useSortKey(page: string, fallback = "newest"): [string, (key: string) => void] {
  const storageKey = `sort:${page}`;
  const [key, setKeyState] = useState(fallback);
  useEffect(() => {
    try {
      const v = window.localStorage.getItem(storageKey);
      if (v) setKeyState(v);
    } catch {
      /* ignore */
    }
  }, [storageKey]);
  const setKey = useCallback(
    (k: string) => {
      setKeyState(k);
      try {
        window.localStorage.setItem(storageKey, k);
      } catch {
        /* ignore */
      }
    },
    [storageKey],
  );
  return [key, setKey];
}
