/**
 * The day/night toggle. A click cycles light → dark → system; its menu picks one directly
 * or returns to the Settings default. The icon shows what is on screen; "system" adds a
 * monitor badge.
 */
import { Check, Monitor, Moon, Sun } from "lucide-react";

import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { nextMode, themeStore, useTheme, type ThemeMode } from "@/lib/theme";
import { cn } from "@/lib/utils";

const LABEL: Record<ThemeMode, string> = { light: "Light", dark: "Dark", system: "System" };

export function ThemeToggle({ className }: { className?: string | undefined }) {
  const { mode, theme, chosen, defaultMode } = useTheme();
  const Icon = theme === "dark" ? Moon : Sun;
  const next = nextMode(mode);
  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>
        <button
          type="button"
          onClick={() => themeStore.set(next)}
          className={cn(
            "relative inline-flex h-8 w-8 items-center justify-center rounded-md border border-transparent text-muted-foreground hover:border-border hover:bg-accent hover:text-foreground",
            className,
          )}
          aria-label={`Colour mode: ${LABEL[mode]}. Switch to ${LABEL[next]}`}
          title={`${LABEL[mode]} mode — click for ${LABEL[next]}, right-click for options (Shift+Alt+L)`}
        >
          <Icon className="h-4 w-4" />
          {mode === "system" && (
            <Monitor className="absolute right-1 bottom-1 h-2.5 w-2.5 rounded-sm bg-background text-primary" />
          )}
        </button>
      </ContextMenuTrigger>
      <ContextMenuContent className="w-48">
        {(["light", "dark", "system"] as const).map((m) => (
          <ContextMenuItem
            key={m}
            onSelect={() => themeStore.set(m)}
            className="flex items-center gap-2"
          >
            <Check className={cn("h-3.5 w-3.5", chosen === m ? "opacity-100" : "opacity-0")} />
            {LABEL[m]}
          </ContextMenuItem>
        ))}
        <ContextMenuSeparator />
        <ContextMenuItem onSelect={() => themeStore.set(null)} className="flex items-center gap-2">
          <Check className={cn("h-3.5 w-3.5", chosen === null ? "opacity-100" : "opacity-0")} />
          Settings default ({LABEL[defaultMode]})
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  );
}
