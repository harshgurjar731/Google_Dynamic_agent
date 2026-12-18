/**
 * The frontend's own settings (Settings → Frontend & Design): defaults, a
 * localStorage cache so reloads paint correctly, and `applyUiConfig`.
 * The defaults must match the backend registry.
 */
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { QK } from "@/api/queryKeys";
import { settingsApi } from "@/api/settings";
import { UI_CACHE_KEY, type Theme } from "@/lib/theme";

export const UI_DEFAULTS = {
  UI_ACCENT: "indigo",
  UI_COLOR_MODE: "light",
  UI_SURFACE_TONE: "neutral",
  UI_RADIUS: "default",
  UI_FONT_BODY: "rubik",
  UI_FONT_DISPLAY: "space-mono",
  UI_TEXT_SCALE: "default",
  UI_BACKGROUND_EFFECTS: true,
  UI_BRAND_TITLE: "Agentic AI",
  UI_BRAND_SUBTITLE: "Design Patterns",
  UI_DOCUMENT_TITLE: "Agentic AI Design Patterns",
  UI_SIDEBAR_COLLAPSED: true,
  UI_NAV_LAYOUT: "",
  UI_TOAST_POSITION: "top-right",
  UI_API_TIMEOUT_SECONDS: 120,
  UI_HEALTH_POLL_SECONDS: 30,
  UI_HEALTH_PAGE_POLL_SECONDS: 15,
};

export type UiConfig = typeof UI_DEFAULTS;

export interface AccentDef {
  label: string;
  base: string;
  end: string;
  hue: number;
  darkText?: boolean;
}

export const ACCENTS: Record<string, AccentDef> = {
  ember: { label: "Ember", base: "oklch(0.68 0.19 38)", end: "oklch(0.62 0.21 20)", hue: 38 },
  indigo: { label: "Indigo", base: "oklch(0.58 0.2 277)", end: "oklch(0.55 0.22 300)", hue: 277 },
  violet: { label: "Violet", base: "oklch(0.6 0.22 300)", end: "oklch(0.58 0.22 325)", hue: 300 },
  blue: { label: "Blue", base: "oklch(0.62 0.19 255)", end: "oklch(0.6 0.17 230)", hue: 255 },
  cyan: {
    label: "Cyan",
    base: "oklch(0.78 0.13 210)",
    end: "oklch(0.72 0.14 230)",
    hue: 210,
    darkText: true,
  },
  emerald: {
    label: "Emerald",
    base: "oklch(0.72 0.16 160)",
    end: "oklch(0.68 0.15 180)",
    hue: 160,
    darkText: true,
  },
  amber: {
    label: "Amber",
    base: "oklch(0.8 0.16 80)",
    end: "oklch(0.74 0.17 60)",
    hue: 80,
    darkText: true,
  },
  rose: { label: "Rose", base: "oklch(0.64 0.21 15)", end: "oklch(0.6 0.22 355)", hue: 15 },
};

export interface ToneDef {
  label: string;
  hue: number;
  chroma: number;
}

export const TONES: Record<string, ToneDef> = {
  neutral: { label: "Neutral", hue: 0, chroma: 0 },
  warm: { label: "Warm", hue: 60, chroma: 0.012 },
  cool: { label: "Cool", hue: 240, chroma: 0.014 },
  midnight: { label: "Midnight", hue: 265, chroma: 0.03 },
};

export const RADII: Record<string, { label: string; rem: number }> = {
  sharp: { label: "Sharp", rem: 0.25 },
  default: { label: "Default", rem: 0.5 },
  rounded: { label: "Rounded", rem: 0.75 },
  extra: { label: "Extra round", rem: 1 },
};

export const SCALES: Record<string, { label: string; percent: number }> = {
  compact: { label: "Compact", percent: 94 },
  default: { label: "Default", percent: 100 },
  comfortable: { label: "Comfortable", percent: 106 },
  large: { label: "Large", percent: 112 },
};

export interface FontDef {
  label: string;
  family: string;
  /** Google Fonts css2 family spec, or "" for system fonts. */
  google: string;
}

export const BODY_FONTS: Record<string, FontDef> = {
  rubik: {
    label: "Rubik",
    family: "'Rubik', ui-sans-serif, system-ui, sans-serif",
    google: "Rubik:wght@300;400;500;600;700",
  },
  inter: {
    label: "Inter",
    family: "'Inter', ui-sans-serif, system-ui, sans-serif",
    google: "Inter:wght@300;400;500;600;700",
  },
  "ibm-plex-sans": {
    label: "IBM Plex Sans",
    family: "'IBM Plex Sans', ui-sans-serif, system-ui, sans-serif",
    google: "IBM+Plex+Sans:wght@300;400;500;600;700",
  },
  "dm-sans": {
    label: "DM Sans",
    family: "'DM Sans', ui-sans-serif, system-ui, sans-serif",
    google: "DM+Sans:wght@300;400;500;600;700",
  },
  system: {
    label: "System",
    family: "ui-sans-serif, system-ui, -apple-system, 'Segoe UI', sans-serif",
    google: "",
  },
};

export const MONO_FONTS: Record<string, FontDef> = {
  "space-mono": {
    label: "Space Mono",
    family: "'Space Mono', ui-monospace, monospace",
    google: "Space+Mono:wght@400;700",
  },
  "jetbrains-mono": {
    label: "JetBrains Mono",
    family: "'JetBrains Mono', ui-monospace, monospace",
    google: "JetBrains+Mono:wght@400;500;700",
  },
  "ibm-plex-mono": {
    label: "IBM Plex Mono",
    family: "'IBM Plex Mono', ui-monospace, monospace",
    google: "IBM+Plex+Mono:wght@400;500;700",
  },
};

// ── cache and merging ─────────────────────────────────────────────────

export function readUiCache(): Partial<UiConfig> {
  try {
    const raw = window.localStorage.getItem(UI_CACHE_KEY);
    return raw ? (JSON.parse(raw) as Partial<UiConfig>) : {};
  } catch {
    return {};
  }
}

export function writeUiCache(cfg: Partial<UiConfig>): void {
  try {
    window.localStorage.setItem(UI_CACHE_KEY, JSON.stringify(cfg));
  } catch {
    /* ignore */
  }
}

function clean(src: Record<string, unknown> | undefined | null): Partial<UiConfig> {
  const out: Record<string, unknown> = {};
  if (!src) return out as Partial<UiConfig>;
  for (const k of Object.keys(UI_DEFAULTS)) {
    const v = src[k];
    if (v !== undefined && v !== null) out[k] = v;
  }
  return out as Partial<UiConfig>;
}

/** Defaults ← cache ← server. */
export function effectiveUiConfig(
  server?: Record<string, unknown> | null,
  cache?: Partial<UiConfig> | null,
): UiConfig {
  return {
    ...UI_DEFAULTS,
    ...clean(cache as Record<string, unknown> | undefined),
    ...clean(server),
  };
}

export function useServerUi(): { ui: Record<string, unknown> | undefined; isLoaded: boolean } {
  const { data, isSuccess } = useQuery({
    queryKey: QK.publicConfig(),
    queryFn: settingsApi.public,
    staleTime: 60_000,
  });
  return { ui: data?.ui, isLoaded: isSuccess };
}

/** The cache is merged only after mount, to avoid hydration mismatches. */
export function useUiConfig(): UiConfig {
  const { ui } = useServerUi();
  const [cache, setCache] = useState<Partial<UiConfig> | null>(null);
  useEffect(() => setCache(readUiCache()), []);
  return effectiveUiConfig(ui, cache);
}

// ── applying ──────────────────────────────────────────────────────────

const ACCENT_VARS = [
  "--primary",
  "--primary-foreground",
  "--ring",
  "--indigo",
  "--sidebar-primary",
  "--sidebar-primary-foreground",
  "--sidebar-ring",
  "--accent-gradient-from",
  "--accent-gradient-to",
  "--glow",
];
const TONE_VARS = [
  "--background",
  "--card",
  "--popover",
  "--muted",
  "--secondary",
  "--border",
  "--input",
  "--sidebar",
  "--sidebar-border",
];

function setVars(root: HTMLElement, vars: Record<string, string>): void {
  for (const [k, v] of Object.entries(vars)) root.style.setProperty(k, v);
}

function removeVars(root: HTMLElement, names: string[]): void {
  for (const n of names) root.style.removeProperty(n);
}

function toneSurfaces(tone: ToneDef, theme: Theme): Record<string, string> {
  const { hue: h, chroma: c } = tone;
  if (theme === "dark") {
    return {
      "--background": `oklch(0.145 ${c} ${h})`,
      "--card": `oklch(0.185 ${c} ${h})`,
      "--popover": `oklch(0.185 ${c} ${h})`,
      "--muted": `oklch(0.24 ${c} ${h})`,
      "--secondary": `oklch(0.24 ${c} ${h})`,
      "--border": `oklch(0.28 ${c} ${h} / 70%)`,
      "--input": `oklch(0.3 ${c} ${h})`,
      "--sidebar": `oklch(0.16 ${c} ${h})`,
      "--sidebar-border": `oklch(0.26 ${c} ${h})`,
    };
  }
  const lc = c * 0.6;
  return {
    "--background": `oklch(0.99 ${lc} ${h})`,
    "--card": `oklch(1 ${lc} ${h})`,
    "--popover": `oklch(1 ${lc} ${h})`,
    "--muted": `oklch(0.96 ${lc} ${h})`,
    "--secondary": `oklch(0.96 ${lc} ${h})`,
    "--border": `oklch(0.9 ${lc} ${h})`,
    "--input": `oklch(0.9 ${lc} ${h})`,
    "--sidebar": `oklch(0.975 ${lc} ${h})`,
    "--sidebar-border": `oklch(0.9 ${lc} ${h})`,
  };
}

function applyFonts(cfg: UiConfig): void {
  const body = BODY_FONTS[cfg.UI_FONT_BODY] ?? BODY_FONTS["rubik"];
  const mono = MONO_FONTS[cfg.UI_FONT_DISPLAY] ?? MONO_FONTS["space-mono"];
  if (!body || !mono) return;
  const families = [body.google, mono.google].filter(Boolean);
  const href = families.length
    ? `https://fonts.googleapis.com/css2?${families.map((f) => `family=${f}`).join("&")}&display=swap`
    : "";
  let link = document.getElementById("ui-font-link") as HTMLLinkElement | null;
  if (href) {
    if (!link) {
      link = document.createElement("link");
      link.id = "ui-font-link";
      link.rel = "stylesheet";
      document.head.appendChild(link);
    }
    if (link.href !== href) link.href = href;
  } else if (link) {
    link.remove();
  }
  // Tailwind inlines theme fonts into utilities, so override with !important.
  let style = document.getElementById("ui-font-style") as HTMLStyleElement | null;
  if (!style) {
    style = document.createElement("style");
    style.id = "ui-font-style";
    document.head.appendChild(style);
  }
  const css = `:root{--font-sans:${body.family};--font-mono:${mono.family};}
body,.font-sans{font-family:${body.family} !important;}
code,pre,kbd,samp,.font-mono,.font-display{font-family:${mono.family} !important;}`;
  if (style.textContent !== css) style.textContent = css;
}

export function applyUiConfig(
  cfg: UiConfig,
  theme: Theme,
  renames: Record<string, string> = {},
): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;

  // Accent: the default leaves the stylesheet untouched.
  const accent = ACCENTS[cfg.UI_ACCENT];
  if (!accent || cfg.UI_ACCENT === UI_DEFAULTS.UI_ACCENT) {
    removeVars(root, ACCENT_VARS);
  } else {
    const fg = accent.darkText ? "oklch(0.18 0 0)" : "oklch(0.985 0 0)";
    setVars(root, {
      "--primary": accent.base,
      "--primary-foreground": fg,
      "--ring": accent.base,
      "--indigo": accent.base,
      "--sidebar-primary": accent.base,
      "--sidebar-primary-foreground": fg,
      "--sidebar-ring": accent.base,
      "--accent-gradient-from": accent.base,
      "--accent-gradient-to": accent.end,
      "--glow": `oklch(0.65 0.2 ${accent.hue} / 35%)`,
    });
  }

  // Surface tone: neutral leaves the stylesheet untouched.
  const tone = TONES[cfg.UI_SURFACE_TONE];
  if (!tone || cfg.UI_SURFACE_TONE === UI_DEFAULTS.UI_SURFACE_TONE) removeVars(root, TONE_VARS);
  else setVars(root, toneSurfaces(tone, theme));

  const radius = RADII[cfg.UI_RADIUS] ?? RADII["default"];
  if (radius) root.style.setProperty("--radius", `${radius.rem}rem`);
  const scale = SCALES[cfg.UI_TEXT_SCALE] ?? SCALES["default"];
  if (scale) root.style.fontSize = scale.percent === 100 ? "" : `${scale.percent}%`;

  applyFonts(cfg);
  root.classList.toggle("no-bg-effects", cfg.UI_BACKGROUND_EFFECTS === false);
  applyTitle(cfg.UI_DOCUMENT_TITLE || UI_DEFAULTS.UI_DOCUMENT_TITLE, renames);
}

let lastProduct = UI_DEFAULTS.UI_DOCUMENT_TITLE;

/**
 * Replaces the default product name and renamed page names in `document.title`.
 * Idempotent: running it twice gives the same title, and it never flips back.
 */
export function applyTitle(name: string, renames: Record<string, string> = {}): void {
  if (typeof document === "undefined") return;
  let title = document.title;
  for (const from of new Set([UI_DEFAULTS.UI_DOCUMENT_TITLE, lastProduct])) {
    if (from && from !== name && title.includes(from)) title = title.split(from).join(name);
  }
  lastProduct = name;
  for (const [from, to] of Object.entries(renames)) {
    if (!from || !to || from === to || title.includes(to)) continue;
    title = title.replace(
      new RegExp(`(^|[\\s|·—-])${from.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?=$|[\\s|·—-])`),
      `$1${to}`,
    );
  }
  if (title !== document.title) document.title = title;
}
