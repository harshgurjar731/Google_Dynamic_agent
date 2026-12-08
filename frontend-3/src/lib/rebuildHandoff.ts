/**
 * Hands a failure seen in a workflow run's step to the tool or activity page, which
 * opens "Rebuild from an error" prefilled with it. sessionStorage, never the URL:
 * errors and inputs are long and must not end up in history or shared links.
 */
import type { RebuildPrefill } from "@/components/tools/ToolTestDialog";

const PREFIX = "rebuild-handoff:";

export function handOffRebuild(toolName: string, prefill: RebuildPrefill): void {
  try {
    window.sessionStorage.setItem(PREFIX + toolName, JSON.stringify(prefill));
  } catch {
    /* the page opens without a prefill */
  }
}

export function takeRebuildHandoff(toolName: string): RebuildPrefill | null {
  try {
    const key = PREFIX + toolName;
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return null;
    window.sessionStorage.removeItem(key);
    const value = JSON.parse(raw) as RebuildPrefill;
    return value && typeof value.error === "string" ? value : null;
  } catch {
    return null;
  }
}
