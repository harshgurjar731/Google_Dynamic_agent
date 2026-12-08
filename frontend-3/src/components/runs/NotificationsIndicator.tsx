/** The header notification bell: finished/failed runs and steps waiting for review. */
import { useEffect, useState } from "react";
import { Bell, BellRing, CheckCheck, CheckCircle2, Trash2, UserCheck, XCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { formatRelative } from "@/lib/status";
import { cn } from "@/lib/utils";
import { useExecutionWatch, type AppNotification } from "@/stores/executionWatch";

import { useOpenNotification } from "./ExecutionWatcher";

function useDesktopPermission(): [NotificationPermission | "unsupported", () => void] {
  const [perm, setPerm] = useState<NotificationPermission | "unsupported">("unsupported");
  useEffect(() => {
    if (typeof window !== "undefined" && "Notification" in window) setPerm(Notification.permission);
  }, []);
  const ask = () => {
    if (!("Notification" in window)) return;
    void Notification.requestPermission().then(setPerm);
  };
  return [perm, ask];
}

const ICON = { review: UserCheck, completed: CheckCircle2, failed: XCircle } as const;
const TONE = { review: "text-indigo", completed: "text-emerald", failed: "text-red" } as const;

function Row({ n, onOpen }: { n: AppNotification; onOpen: () => void }) {
  const Icon = ICON[n.kind];
  return (
    <button
      type="button"
      onClick={onOpen}
      className={cn(
        "flex w-full items-start gap-2 rounded-lg p-2 text-left hover:bg-accent/50",
        !n.read && "bg-primary/5",
      )}
    >
      <Icon className={cn("mt-0.5 h-4 w-4 shrink-0", TONE[n.kind])} />
      <div className="min-w-0 flex-1">
        <p className={cn("truncate text-sm", !n.read && "font-semibold")}>{n.title}</p>
        {n.body && <p className="line-clamp-2 text-xs text-muted-foreground">{n.body}</p>}
        <p className="mt-0.5 text-[11px] text-muted-foreground">{formatRelative(n.created_at)}</p>
      </div>
      {!n.read && <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-primary" />}
    </button>
  );
}

export function NotificationsIndicator() {
  const notifications = useExecutionWatch((s) => s.notifications);
  const { markRead, markAllRead, clear } = useExecutionWatch.getState();
  const openNotification = useOpenNotification();
  const [perm, ask] = useDesktopPermission();
  const unread = notifications.filter((n) => !n.read).length;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="icon-sm" className="relative" aria-label="Notifications">
          {unread ? <BellRing className="h-4 w-4 text-primary" /> : <Bell className="h-4 w-4" />}
          {unread > 0 && (
            <span className="absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[9px] font-bold text-primary-foreground">
              {unread > 9 ? "9+" : unread}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96 p-2">
        <div className="flex items-center justify-between gap-2 px-2 pb-2">
          <p className="eyebrow">Notifications</p>
          <div className="flex gap-1">
            {unread > 0 && (
              <Button size="xs" variant="ghost" onClick={markAllRead}>
                <CheckCheck />
                Mark all read
              </Button>
            )}
            {notifications.length > 0 && (
              <Button size="xs" variant="ghost" onClick={clear}>
                <Trash2 />
                Clear
              </Button>
            )}
          </div>
        </div>
        {perm === "default" && (
          <button
            type="button"
            onClick={ask}
            className="mb-2 w-full rounded-lg border border-dashed border-border p-2 text-left text-xs text-muted-foreground hover:bg-accent/40"
          >
            Get a desktop notification when a run finishes in the background —{" "}
            <span className="text-primary">allow</span>
          </button>
        )}
        <div className="custom-scrollbar max-h-96 space-y-0.5 overflow-y-auto">
          {notifications.length === 0 ? (
            <p className="px-2 py-6 text-center text-sm text-muted-foreground">Nothing yet.</p>
          ) : (
            notifications.map((n) => (
              <Row
                key={n.id}
                n={n}
                onOpen={() => {
                  markRead(n.id);
                  openNotification(n);
                }}
              />
            ))
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}
