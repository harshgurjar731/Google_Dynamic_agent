/**
 * Drag-to-resize for side panels. `useResizablePanel` owns the clamped width (remembered per
 * panel in localStorage, read after mount) and a `dragging` flag; `ResizeHandle` is the grip
 * (drag, arrow keys when focused, double-click to reset). The parent must be
 * `position: relative` and must not clip the handle. Dragging toward the outside grows it.
 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
} from "react";

import { cn } from "@/lib/utils";

export type PanelEdge = "left" | "right";

export interface ResizablePanel {
  width: number;
  setWidth: (w: number) => void;
  reset: () => void;
  dragging: boolean;
  setDragging: (d: boolean) => void;
  min: number;
  max: number;
  edge: PanelEdge;
  defaultWidth: number;
}

const PREFIX = "panel-width:";

export function useResizablePanel({
  storageKey,
  defaultWidth,
  min,
  max,
  edge = "right",
}: {
  storageKey: string;
  defaultWidth: number;
  min: number;
  max: number;
  edge?: PanelEdge;
}): ResizablePanel {
  const clamp = useCallback((w: number) => Math.round(Math.min(max, Math.max(min, w))), [min, max]);
  const [width, setRaw] = useState(defaultWidth);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    try {
      const v = Number(window.localStorage.getItem(PREFIX + storageKey));
      if (Number.isFinite(v) && v > 0) setRaw(clamp(v));
    } catch {
      /* no storage */
    }
  }, [storageKey, clamp]);

  const setWidth = useCallback(
    (w: number) => {
      const next = clamp(w);
      setRaw(next);
      try {
        window.localStorage.setItem(PREFIX + storageKey, String(next));
      } catch {
        /* no storage */
      }
    },
    [clamp, storageKey],
  );

  const reset = useCallback(() => {
    setRaw(defaultWidth);
    try {
      window.localStorage.removeItem(PREFIX + storageKey);
    } catch {
      /* no storage */
    }
  }, [defaultWidth, storageKey]);

  return { width, setWidth, reset, dragging, setDragging, min, max, edge, defaultWidth };
}

export function ResizeHandle({
  panel,
  label = "Resize panel",
  inset = 0,
  className,
}: {
  panel: ResizablePanel;
  label?: string;
  inset?: number;
  className?: string | undefined;
}) {
  const start = useRef<{ x: number; w: number } | null>(null);
  const sign = panel.edge === "right" ? 1 : -1;

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    start.current = { x: e.clientX, w: panel.width };
    e.currentTarget.setPointerCapture(e.pointerId);
    panel.setDragging(true);
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!start.current) return;
    panel.setWidth(start.current.w + sign * (e.clientX - start.current.x));
  };
  const end = (e: PointerEvent<HTMLDivElement>) => {
    if (!start.current) return;
    start.current = null;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      /* already released */
    }
    panel.setDragging(false);
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
  };
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 48 : 16;
    if (e.key === "ArrowLeft") panel.setWidth(panel.width - sign * step);
    else if (e.key === "ArrowRight") panel.setWidth(panel.width + sign * step);
    else if (e.key === "Home") panel.setWidth(panel.min);
    else if (e.key === "End") panel.setWidth(panel.max);
    else return;
    e.preventDefault();
  };

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuemin={panel.min}
      aria-valuemax={panel.max}
      aria-valuenow={panel.width}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={end}
      onPointerCancel={end}
      onDoubleClick={panel.reset}
      onKeyDown={onKeyDown}
      title={`${label} — double-click to reset`}
      style={panel.edge === "right" ? { right: -3 - inset } : { left: -3 - inset }}
      className={cn(
        "group absolute top-0 bottom-0 z-30 w-1.5 cursor-col-resize touch-none outline-none",
        className,
      )}
    >
      <span
        className={cn(
          "absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-transparent transition-colors",
          "group-hover:bg-primary/50 group-focus-visible:bg-primary",
          panel.dragging && "bg-primary",
        )}
      />
    </div>
  );
}
