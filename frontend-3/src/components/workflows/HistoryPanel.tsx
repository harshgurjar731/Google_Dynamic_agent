/** A workflow's run history in a side sheet: executions, metrics, and bulk cancel or terminate. */
import { useQuery } from "@tanstack/react-query";

import { workflowsApi } from "@/api";
import { StatTile } from "@/components/shared/PageHeader";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { formatDuration } from "@/lib/status";

import { ExecutionsDashboard } from "./ExecutionsDashboard";

export function WorkflowHistoryPanel({
  name,
  open,
  onOpenChange,
}: {
  name: string | null;
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const { data: m } = useQuery({
    queryKey: ["workflow", name ?? "", "metrics"],
    queryFn: () => workflowsApi.metrics(name!),
    enabled: open && !!name,
  });
  return (
    <Sheet open={open && !!name} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-3xl">
        <SheetHeader>
          <SheetTitle className="font-mono">{name}</SheetTitle>
          <SheetDescription>Run history</SheetDescription>
        </SheetHeader>
        <div className="space-y-4 px-4 pb-6">
          {m && (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <StatTile label="Runs" value={m.total} />
              <StatTile
                label="Succeeded"
                value={
                  m.success_rate != null
                    ? `${Math.round(m.success_rate * (m.success_rate <= 1 ? 100 : 1))}%`
                    : m.completed
                }
              />
              <StatTile label="Failed" value={m.failed} />
              <StatTile label="Avg duration" value={formatDuration(m.avg_duration_ms)} />
            </div>
          )}
          {name && <ExecutionsDashboard workflowName={name} />}
        </div>
      </SheetContent>
    </Sheet>
  );
}
