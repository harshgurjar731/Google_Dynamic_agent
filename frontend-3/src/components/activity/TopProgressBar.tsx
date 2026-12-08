/**
 * The strip along the top of every page: page data loading and actions in flight, filled only
 * as far as they have measurably got. The one place page loading is counted.
 */
import { useEffect, useRef, useState } from "react";

import { opFraction } from "@/lib/ops/describe";
import { cn } from "@/lib/utils";
import { useOpsStore } from "@/stores/ops";

import { isLoading, loadPercent, usePageLoad, usePageLoadTracking } from "./usePageLoad";

export function TopProgressBar() {
  usePageLoadTracking();
  const page = usePageLoad();
  const actionFraction = useOpsStore((s) => {
    const pending = Object.values(s.ops).filter((o) => o.status === "pending" && !o.background);
    if (!pending.length) return undefined;
    const fractions = pending.map(opFraction).filter((f): f is number => f !== null);
    return fractions.length ? Math.min(...fractions) : null;
  });
  const loading = isLoading(page) || actionFraction !== undefined;
  const pagePct = loadPercent(page);
  const target =
    actionFraction !== undefined
      ? actionFraction === null
        ? null
        : actionFraction * 100
      : isLoading(page)
        ? pagePct
        : 100;

  const [visible, setVisible] = useState(false);
  const [width, setWidth] = useState(0);
  const hideTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (loading) {
      if (hideTimer.current) clearTimeout(hideTimer.current);
      setVisible(true);
      setWidth((w) => (target === null ? w : Math.max(w, target ?? 0)));
    } else if (visible) {
      // Let the bar reach the end before fading.
      setWidth(100);
      hideTimer.current = setTimeout(() => {
        setVisible(false);
        setWidth(0);
      }, 350);
    }
    return () => {
      if (hideTimer.current) clearTimeout(hideTimer.current);
    };
  }, [loading, target, visible]);

  if (!visible) return null;
  const indeterminate = loading && target === null;
  return (
    <div className="pointer-events-none fixed inset-x-0 top-0 z-[100] h-0.5">
      <div
        className={cn(
          "h-full bg-gradient-brand shadow-[0_0_8px_var(--glow)] transition-[width,opacity] duration-300 ease-out",
          indeterminate && "progress-indeterminate bg-transparent",
          !loading && "opacity-0",
        )}
        style={{ width: indeterminate ? "100%" : `${Math.max(4, width)}%` }}
      />
    </div>
  );
}
