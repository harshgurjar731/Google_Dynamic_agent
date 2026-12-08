/**
 * "Try retrieval" shows exactly what a build with a given goal would receive, per layer.
 * "Feedback" shows how the builds that used each guidance item ended.
 */
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Loader2, Search } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { knowledgeApi } from "@/api/knowledge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

import { StrengthPill } from "./GuidancePanel";

export function TryRetrievalPanel() {
  const [goal, setGoal] = useState("");
  const [proposed, setProposed] = useState(false);
  const [view, setView] = useState<string | null>(null);
  const run = useMutation({
    mutationFn: () => knowledgeApi.retrieve({ goal, include_proposed: proposed }),
    onSuccess: (r) => setView(Object.keys(r.rendered)[0] ?? null),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const r = run.data;
  return (
    <div className="space-y-3">
      <Textarea
        rows={3}
        value={goal}
        onChange={(e) => setGoal(e.target.value)}
        placeholder="Build an agent that answers questions about our refund policy"
      />
      <div className="flex items-center gap-3">
        <Button onClick={() => run.mutate()} disabled={!goal.trim() || run.isPending}>
          {run.isPending ? <Loader2 className="animate-spin" /> : <Search />} Retrieve
        </Button>
        <label className="flex items-center gap-2 text-xs">
          <Switch checked={proposed} onCheckedChange={setProposed} /> Include items waiting for
          review
        </label>
      </div>
      {r && (
        <div className="space-y-3">
          <p className="text-xs text-muted-foreground">
            {r.items.length} item(s) chosen
            {r.embedding_used ? " (with semantic search)" : " (keywords only)"}.
          </p>
          <ul className="space-y-1">
            {r.items.map((it) => (
              <li key={it.id} className="flex items-center gap-2 text-sm">
                <StrengthPill strength={it.strength} /> {it.title}
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap gap-1">
            {Object.keys(r.rendered).map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => setView(v)}
                className={cn(
                  "rounded-full border px-2.5 py-0.5 text-xs",
                  view === v
                    ? "border-primary bg-primary/15 text-primary"
                    : "border-border text-muted-foreground",
                )}
              >
                {v.replace(/_/g, " ")}
              </button>
            ))}
          </div>
          {view && (
            <pre className="custom-scrollbar max-h-80 overflow-auto rounded-md bg-muted/40 p-3 text-[11px] whitespace-pre-wrap">
              {r.rendered[view]}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

export function FeedbackPanel() {
  const q = useQuery({ queryKey: ["knowledge", "feedback"], queryFn: knowledgeApi.feedback });
  if (q.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  const rows = q.data?.items ?? [];
  if (!rows.length)
    return <p className="text-sm text-muted-foreground">No build has used guidance yet.</p>;
  return (
    <div className="space-y-2">
      {q.data?.rollback_threshold !== undefined && (
        <p className="text-xs text-muted-foreground">
          An item is sent back to review after {q.data.rollback_threshold} rolled-back builds.
        </p>
      )}
      <table className="w-full text-sm">
        <thead className="text-left text-xs text-muted-foreground">
          <tr>
            <th className="py-1">Guidance</th>
            <th className="text-right">Used</th>
            <th className="text-right">Accepted</th>
            <th className="text-right">Rolled back</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className="border-t border-border">
              <td className="py-1.5">
                <StrengthPill strength={r.strength} /> {r.title}
              </td>
              <td className="text-right tabular-nums">{r.stats?.used ?? 0}</td>
              <td className="text-right tabular-nums text-emerald-300">
                {r.stats?.accepted_builds ?? 0}
              </td>
              <td className="text-right tabular-nums text-red-300">
                {r.stats?.rolled_back_builds ?? 0}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
