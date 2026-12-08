/**
 * Applies the Frontend & Design settings to the running app: theme tokens, fonts, text scale,
 * tab title and API timeout. Renders nothing. Also owns day/night mode (Shift+Alt+L cycles it).
 * The cache is read in an effect, not during render, so the server render is unaffected.
 */
import { useEffect, useMemo, useState } from "react";
import { useRouterState } from "@tanstack/react-router";

import { api } from "@/api/client";
import { nextMode, themeStore, useTheme, type ThemeMode } from "@/lib/theme";
import {
  applyTitle,
  applyUiConfig,
  effectiveUiConfig,
  readUiCache,
  useServerUi,
  writeUiCache,
  type UiConfig,
} from "@/lib/uiConfig";

import { parseNavLayout, tabRenames } from "./nav-items";

export function AppConfigApplier() {
  const { ui, isLoaded } = useServerUi();
  const { theme } = useTheme();
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const [cache, setCache] = useState<Partial<UiConfig> | null>(null);
  useEffect(() => setCache(readUiCache()), []);

  const cfg = useMemo(() => effectiveUiConfig(ui, cache), [ui, cache]);
  const renames = useMemo(() => tabRenames(parseNavLayout(cfg.UI_NAV_LAYOUT)), [cfg.UI_NAV_LAYOUT]);
  const productName = cfg.UI_DOCUMENT_TITLE;

  useEffect(() => {
    if (cache === null) return;
    themeStore.setDefault(cfg.UI_COLOR_MODE as ThemeMode);
  }, [cfg.UI_COLOR_MODE, cache]);

  useEffect(() => {
    if (cache === null) return;
    applyUiConfig(cfg, theme, renames);
    if (isLoaded) writeUiCache(cfg);
  }, [cfg, theme, renames, isLoaded, cache]);

  useEffect(() => {
    const seconds = Number(cfg.UI_API_TIMEOUT_SECONDS);
    if (Number.isFinite(seconds) && seconds > 0) api.defaults.timeout = seconds * 1000;
  }, [cfg.UI_API_TIMEOUT_SECONDS]);

  // Pages set their own titles on navigation; keep the product name and renames applied.
  useEffect(() => {
    if (typeof document === "undefined") return;
    applyTitle(productName, renames);
    const head = document.querySelector("head");
    if (!head) return;
    const obs = new MutationObserver(() => applyTitle(productName, renames));
    obs.observe(head, { subtree: true, childList: true, characterData: true });
    return () => obs.disconnect();
  }, [productName, renames, pathname]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.shiftKey && e.altKey && !e.ctrlKey && !e.metaKey && e.code === "KeyL") {
        e.preventDefault();
        themeStore.set(nextMode(themeStore.get().mode));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return null;
}
