/**
 * A simple synthesis form that calls the blocking `toolsApi.synthesize`. Legacy: the tools pages
 * synthesise through background runs (`useSynthesisRun`) instead.
 */
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Loader2, Sparkles } from "lucide-react";
import { toast } from "sonner";

import { toolsApi } from "@/api";
import { QK } from "@/api/queryKeys";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/ErrorState";
import { Textarea } from "@/components/ui/textarea";

export function ToolSynthesizer({
  purpose = "tool",
  onDone,
}: {
  purpose?: "tool" | "activity";
  onDone?: (() => void) | undefined;
}) {
  const qc = useQueryClient();
  const [task, setTask] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      await toolsApi.synthesize(task.trim(), purpose);
      toast.success("Tool generated successfully and moved to the Pending Review tab.");
      setTask("");
      await qc.invalidateQueries({ queryKey: QK.tools() });
      onDone?.();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <Textarea
        value={task}
        onChange={(e) => setTask(e.target.value)}
        placeholder="Describe the task the tool should do, with an example input and output."
        className="min-h-[120px]"
      />
      {!!error && <ErrorState error={error} title="Synthesis failed" />}
      <Button onClick={() => void run()} disabled={busy || !task.trim()}>
        {busy ? <Loader2 className="animate-spin" /> : <Sparkles />}{" "}
        {busy ? "Generating…" : "Generate"}
      </Button>
    </div>
  );
}
