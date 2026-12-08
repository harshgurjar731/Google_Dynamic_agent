/**
 * The workflow graph canvas: React Flow with step nodes, theme-aware styling, fullscreen, refit
 * on resize, and an optional step catalog so cards can show each step's configuration.
 */
import { useEffect, useRef, type ReactNode } from "react";
import {
  Background,
  BackgroundVariant,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Connection,
  type EdgeChange,
  type NodeChange,
  type OnSelectionChangeParams,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Maximize2, Minimize2 } from "lucide-react";

import { useTheme } from "@/lib/theme";
import { useFullscreen } from "@/lib/useFullscreen";
import { cn } from "@/lib/utils";
import type { BuilderCatalog } from "@/types";

import { stepNodeTypes } from "./nodes";
import { StepCatalogContext } from "./stepSummary";
import type { StepFlowEdge, StepFlowNode } from "./types";

function RefitOnResize({
  host,
  deps,
}: {
  host: React.RefObject<HTMLDivElement | null>;
  deps: unknown;
}) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    const el = host.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    let t: ReturnType<typeof setTimeout> | null = null;
    const ro = new ResizeObserver(() => {
      if (t) clearTimeout(t);
      t = setTimeout(() => void fitView({ padding: 0.2, duration: 200 }), 120);
    });
    ro.observe(el);
    return () => {
      ro.disconnect();
      if (t) clearTimeout(t);
    };
  }, [host, fitView]);
  useEffect(() => {
    const t = setTimeout(() => void fitView({ padding: 0.2, duration: 200 }), 60);
    return () => clearTimeout(t);
  }, [deps, fitView]);
  return null;
}

export interface GraphCanvasProps {
  nodes: StepFlowNode[];
  edges: StepFlowEdge[];
  catalog?: BuilderCatalog | null | undefined;
  onNodeClick?: ((node: StepFlowNode) => void) | undefined;
  onPaneClick?: (() => void) | undefined;
  editable?: boolean;
  onNodesChange?: ((changes: NodeChange<StepFlowNode>[]) => void) | undefined;
  onEdgesChange?: ((changes: EdgeChange<StepFlowEdge>[]) => void) | undefined;
  onConnect?: ((c: Connection) => void) | undefined;
  onSelectionChange?:
    ((p: OnSelectionChangeParams<StepFlowNode, StepFlowEdge>) => void) | undefined;
  onDrop?:
    | ((
        e: React.DragEvent<HTMLDivElement>,
        project: (p: { x: number; y: number }) => { x: number; y: number },
      ) => void)
    | undefined;
  className?: string | undefined;
  minimap?: boolean;
  fullscreen?: boolean;
  overlay?: ReactNode;
  fitKey?: unknown;
}

function Inner(props: GraphCanvasProps) {
  const host = useRef<HTMLDivElement>(null);
  const { theme } = useTheme();
  const { isFullscreen, toggle } = useFullscreen(host);
  const { screenToFlowPosition } = useReactFlow();
  const {
    nodes,
    edges,
    onNodeClick,
    onPaneClick,
    editable = false,
    onNodesChange,
    onEdgesChange,
    onConnect,
    onSelectionChange,
    onDrop,
    className,
    minimap = true,
    fullscreen = true,
    overlay,
    fitKey,
  } = props;
  return (
    <div
      ref={host}
      className={cn(
        "relative h-full min-h-[360px] w-full overflow-hidden rounded-xl border border-border bg-background",
        isFullscreen && "fixed inset-0 z-50 rounded-none",
        className,
      )}
      onDragOver={
        onDrop
          ? (e) => {
              e.preventDefault();
              e.dataTransfer.dropEffect = "copy";
            }
          : undefined
      }
      onDrop={onDrop ? (e) => onDrop(e, screenToFlowPosition) : undefined}
    >
      <ReactFlow<StepFlowNode, StepFlowEdge>
        nodes={nodes}
        edges={edges}
        nodeTypes={stepNodeTypes}
        colorMode={theme}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        minZoom={0.2}
        maxZoom={1.75}
        proOptions={{ hideAttribution: true }}
        nodesDraggable={editable}
        nodesConnectable={editable}
        elementsSelectable
        deleteKeyCode={editable ? ["Backspace", "Delete"] : null}
        {...(onNodeClick ? { onNodeClick: (_: unknown, n: StepFlowNode) => onNodeClick(n) } : {})}
        {...(onPaneClick ? { onPaneClick } : {})}
        {...(onNodesChange ? { onNodesChange } : {})}
        {...(onEdgesChange ? { onEdgesChange } : {})}
        {...(onConnect ? { onConnect } : {})}
        {...(onSelectionChange ? { onSelectionChange } : {})}
      >
        <Background variant={BackgroundVariant.Dots} gap={18} size={1} />
        <Controls showInteractive={false} position="bottom-left" />
        {minimap && (
          <MiniMap pannable zoomable position="bottom-right" className="!hidden md:!block" />
        )}
        <RefitOnResize host={host} deps={fitKey ?? nodes.length} />
      </ReactFlow>
      {fullscreen && (
        <button
          type="button"
          onClick={() => void toggle()}
          className="absolute top-2 right-2 z-10 rounded-md border border-border bg-background/90 p-1.5 text-muted-foreground hover:text-foreground"
          aria-label={isFullscreen ? "Exit full screen" : "Full screen"}
        >
          {isFullscreen ? (
            <Minimize2 className="h-3.5 w-3.5" />
          ) : (
            <Maximize2 className="h-3.5 w-3.5" />
          )}
        </button>
      )}
      {overlay}
    </div>
  );
}

export function GraphCanvas(props: GraphCanvasProps) {
  return (
    <StepCatalogContext.Provider value={props.catalog ?? null}>
      <ReactFlowProvider>
        <Inner {...props} />
      </ReactFlowProvider>
    </StepCatalogContext.Provider>
  );
}
