/**
 * Every saved state of a workflow, newest first, with restore. A version is recorded on every
 * definition change (an applied revision, a builder save, a restore), and restoring is itself an
 * undoable version.
 */
import { History, RotateCcw } from "lucide-react";

import { CreatedAt } from "@/components/shared/CreatedAt";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import type { WorkflowVersion } from "@/types";

export function VersionHistorySheet({
  versions,
  onRestore,
  busy = false,
}: {
  versions: WorkflowVersion[];
  onRestore: (versionNo: number) => void;
  busy?: boolean;
}) {
  const sorted = [...versions].sort((a, b) => b.version_no - a.version_no);
  const current = sorted[0]?.version_no;
  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button variant="outline" size="sm">
          <History /> History{versions.length ? ` (${versions.length})` : ""}
        </Button>
      </SheetTrigger>
      <SheetContent className="custom-scrollbar w-[400px] overflow-y-auto sm:max-w-[400px]">
        <SheetHeader>
          <SheetTitle>Version history</SheetTitle>
          <SheetDescription>
            Restoring adds a new version, so it can be undone too.
          </SheetDescription>
        </SheetHeader>
        <ul className="space-y-1.5 px-4 pb-6">
          {sorted.map((v) => (
            <li
              key={v.version_no}
              className="flex items-start justify-between gap-2 rounded-md border border-border px-3 py-2"
            >
              <div className="min-w-0">
                <p className="text-sm font-medium">
                  Version {v.version_no}
                  {v.version_no === current && (
                    <span className="ml-2 text-[10px] text-primary">current</span>
                  )}
                </p>
                <p className="truncate text-xs text-muted-foreground">
                  {v.label || v.source || "Saved"}
                </p>
                <p className="text-[11px] text-muted-foreground">
                  {v.step_count} step(s) · <CreatedAt value={v.created_at} />
                </p>
              </div>
              {v.version_no !== current && (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => onRestore(v.version_no)}
                >
                  <RotateCcw /> Restore
                </Button>
              )}
            </li>
          ))}
          {!sorted.length && (
            <p className="text-sm text-muted-foreground">No versions recorded yet.</p>
          )}
        </ul>
      </SheetContent>
    </Sheet>
  );
}
