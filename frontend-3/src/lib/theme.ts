/**
 * Day and night mode. Each viewer picks light, dark or system (kept in
 * localStorage); until they do, the Settings default (`UI_COLOR_MODE`) applies.
 */
import { useSyncExternalStore } from "react";

export type ThemeMode = "light" | "dark" | "system";
export type Theme = "light" | "dark";

export const THEME_STORAGE_KEY = "ui-color-mode";
export const UI_CACHE_KEY = "ui-config-v1";

const MODES: ThemeMode[] = ["light", "dark", "system"];

function isMode(v: unknown): v is ThemeMode {
  return typeof v === "string" && (MODES as string[]).includes(v);
}

let memoryChoice: ThemeMode | null = null;

function readChoice(): ThemeMode | null {
  try {
    const v = window.localStorage.getItem(THEME_STORAGE_KEY);
    return isMode(v) ? v : null;
  } catch {
    return memoryChoice;
  }
}

function systemTheme(): Theme {
  try {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  } catch {
    return "dark";
  }
}

interface ThemeState {
  defaultMode: ThemeMode;
  chosen: ThemeMode | null;
  mode: ThemeMode;
  theme: Theme;
}

function resolve(mode: ThemeMode): Theme {
  return mode === "system" ? systemTheme() : mode;
}

function compute(defaultMode: ThemeMode, chosen: ThemeMode | null): ThemeState {
  const mode = chosen ?? defaultMode;
  return { defaultMode, chosen, mode, theme: resolve(mode) };
}

const SERVER_STATE: ThemeState = {
  defaultMode: "light",
  chosen: null,
  mode: "light",
  theme: "light",
};
let state: ThemeState = SERVER_STATE;
let initialised = false;
const listeners = new Set<() => void>();

export function applyThemeToDocument(theme: Theme): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.setAttribute("data-theme", theme);
  root.classList.toggle("dark", theme === "dark");
  root.style.colorScheme = theme;
}

function emit(next: ThemeState): void {
  const changed =
    next.theme !== state.theme ||
    next.mode !== state.mode ||
    next.chosen !== state.chosen ||
    next.defaultMode !== state.defaultMode;
  state = next;
  if (!changed) return;
  applyThemeToDocument(state.theme);
  listeners.forEach((l) => l());
}

function init(): void {
  if (initialised || typeof window === "undefined") return;
  initialised = true;
  let cachedDefault: ThemeMode = "light";
  try {
    const raw = window.localStorage.getItem(UI_CACHE_KEY);
    const cached = raw ? (JSON.parse(raw) as Record<string, unknown>) : null;
    if (cached && isMode(cached["UI_COLOR_MODE"])) cachedDefault = cached["UI_COLOR_MODE"];
  } catch {
    /* ignore */
  }
  state = compute(cachedDefault, readChoice());
  try {
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
      if (state.mode === "system") emit(compute(state.defaultMode, state.chosen));
    });
  } catch {
    /* ignore */
  }
  window.addEventListener("storage", (e) => {
    if (e.key === THEME_STORAGE_KEY) emit(compute(state.defaultMode, readChoice()));
  });
}

export const themeStore = {
  subscribe(listener: () => void): () => void {
    init();
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
  get(): ThemeState {
    init();
    return state;
  },
  /** Persist the viewer's choice; `null` returns to the Settings default. */
  set(mode: ThemeMode | null): void {
    init();
    memoryChoice = mode;
    try {
      if (mode) window.localStorage.setItem(THEME_STORAGE_KEY, mode);
      else window.localStorage.removeItem(THEME_STORAGE_KEY);
    } catch {
      /* in-memory only */
    }
    const root = document.documentElement;
    root.classList.add("theme-switching");
    window.setTimeout(() => root.classList.remove("theme-switching"), 260);
    emit(compute(state.defaultMode, mode));
  },
  setDefault(mode: ThemeMode): void {
    init();
    if (!isMode(mode)) return;
    emit(compute(mode, state.chosen));
  },
};

export function useTheme(): ThemeState & { setMode: (m: ThemeMode | null) => void } {
  const s = useSyncExternalStore(themeStore.subscribe, themeStore.get, () => SERVER_STATE);
  return { ...s, setMode: themeStore.set };
}

export function nextMode(mode: ThemeMode): ThemeMode {
  return mode === "light" ? "dark" : mode === "dark" ? "system" : "light";
}

/** Inline `<head>` script: applies the stored choice, else the cached UI_COLOR_MODE, else light (the UI_COLOR_MODE default). Dependency-free. */
export const THEME_BOOT_SCRIPT = `(function(){try{var m=null;try{m=localStorage.getItem(${JSON.stringify(
  THEME_STORAGE_KEY,
)});}catch(e){}if(m!=="light"&&m!=="dark"&&m!=="system"){m=null;try{var c=JSON.parse(localStorage.getItem(${JSON.stringify(
  UI_CACHE_KEY,
)})||"null");if(c&&(c.UI_COLOR_MODE==="light"||c.UI_COLOR_MODE==="dark"||c.UI_COLOR_MODE==="system"))m=c.UI_COLOR_MODE;}catch(e){}}if(!m)m="light";var t=m==="system"?(window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light"):m;var r=document.documentElement;r.setAttribute("data-theme",t);if(t==="dark")r.classList.add("dark");else r.classList.remove("dark");r.style.colorScheme=t;}catch(e){}})();`;
