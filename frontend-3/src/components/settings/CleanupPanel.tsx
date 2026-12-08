/**
 * Settings → Cleanup: delete what the project has accumulated, one area at a time or all of it
 * ("Complete cleanup", back to a fresh install with the seeds restored), and clear this browser's
 * data. Every run needs the confirmation phrase.
 *
 * Nearly every page's data changes after a cleanup, so all queries are invalidated. The page
 * reloads after a browser cleanup, because in-memory stores would write their data straight back;
 * the result survives the reload in sessionStorage.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Cloud, Loader2, MonitorX, Trash2, XCircle } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { settingsApi, type CleanupResult, type CleanupTarget } from "@/api/settings";
import { vaultToken } from "@/api/vault";
import { SectionCard } from "@/components/shared/SectionCard";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { PROVIDER } from "@/lib/provider";

const RESULT_KEY = "cleanup-browser-result";

export function browserItemCount(): number {
  try {
    return window.localStorage.length;
  } catch {
    return 0;
  }
}

/** Chat sessions, planner history, background runs, saved run inputs and every other local item. */
export function clearBrowserData(): number {
  const n = browserItemCount();
  try {
    window.localStorage.clear();
  } catch {
    /* storage unavailable */
  }
  return n;
}

export function readStoredResult(): { removed: number; at: string } | null {
  try {
    const raw = window.sessionStorage.getItem(RESULT_KEY);
    return raw ? (JSON.parse(raw) as { removed: number; at: string }) : null;
  } catch {
    return null;
  }
}

export function writeStoredResult(r: { removed: number; at: string } | null) {
  try {
    if (r) window.sessionStorage.setItem(RESULT_KEY, JSON.stringify(r));
    else window.sessionStorage.removeItem(RESULT_KEY);
  } catch {
    /* storage unavailable */
  }
}

const GROUP_LABEL: Record<string, string> = {
  build: "What was built",
  knowledge: "Knowledge",
  governance: "Governance",
  deployment: "Deployment",
  activity: "Activity",
  platform: "Platform",
};

function ConfirmDialog({
  open,
  onOpenChange,
  phrase,
  title,
  description,
  onConfirm,
  busy,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  phrase: string;
  title: string;
  description: string;
  onConfirm: () => void;
  busy: boolean;
}) {
  const [typed, setTyped] = useState("");
  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) setTyped("");
        onOpenChange(o);
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        <p className="text-sm">
          Type <span className="font-mono font-semibold">{phrase}</span> to confirm.
        </p>
        <Input
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          placeholder={phrase}
          autoFocus
        />
        <DialogFooter>
          <Button variant="destructive" disabled={typed !== phrase || busy} onClick={onConfirm}>
            {busy ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function TargetRow({
  target,
  checked,
  onCheck,
}: {
  target: CleanupTarget;
  checked: boolean;
  onCheck: (c: boolean) => void;
}) {
  return (
    <label className="flex items-start gap-3 px-3 py-2 text-sm">
      <Checkbox checked={checked} onCheckedChange={(c) => onCheck(c === true)} className="mt-0.5" />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2 font-medium">
          {target.title}
          {target.remote && (
            <span
              className="inline-flex items-center gap-0.5 rounded-full border border-sky-500/30 px-1.5 text-[10px] text-sky-300"
              title={`Deleted in ${PROVIDER.cloud} too`}
            >
              <Cloud className="h-3 w-3" /> {PROVIDER.cloud}
            </span>
          )}
          {target.id === "vault" && (
            <span className="text-[10px] text-amber-300">needs the vault admin token</span>
          )}
        </span>
        <span className="block text-xs text-muted-foreground">{target.description}</span>
      </span>
      <span className="w-16 text-right text-xs tabular-nums">
        {target.error ? (
          <span className="text-red-400" title={target.error}>
            ?
          </span>
        ) : (
          (target.count ?? "…")
        )}
      </span>
    </label>
  );
}

function ResultCard({ result, targets }: { result: CleanupResult; targets: CleanupTarget[] }) {
  const title = (id: string) =>
    id === "_seeds" ? "Restoring the seeds" : (targets.find((t) => t.id === id)?.title ?? id);
  return (
    <div className="space-y-1 rounded-lg border border-border p-3 text-sm">
      <p className="font-medium">
        {result.ok ? "Cleanup finished." : "Cleanup finished with problems."}
      </p>
      <ul className="space-y-1">
        {Object.entries(result.results).map(([id, r]) => (
          <li key={id} className="flex items-start gap-2 text-xs">
            {r.ok ? (
              <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
            ) : (
              <XCircle className="h-3.5 w-3.5 text-red-400" />
            )}
            <span className="flex-1">
              {title(id)}: {r.removed} removed{" "}
              <span className="text-muted-foreground">({r.seconds}s)</span>
              {r.errors.map((e, i) => (
                <span key={i} className="block text-red-400">
                  {e}
                </span>
              ))}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function CleanupPanel() {
  const qc = useQueryClient();
  const preview = useQuery({ queryKey: ["cleanup-preview"], queryFn: settingsApi.cleanupPreview });
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [confirm, setConfirm] = useState<null | "chosen" | "everything" | "browser">(null);
  const [result, setResult] = useState<CleanupResult | null>(null);
  const [browserResult] = useState(readStoredResult);
  const phrase = preview.data?.confirm_phrase ?? "DELETE";
  const targets = preview.data?.targets ?? [];
  const groups = [...new Set(targets.map((t) => t.group))];

  const run = useMutation({
    mutationFn: (everything: boolean) =>
      settingsApi.cleanup(
        { confirm: phrase, ...(everything ? { everything: true } : { targets: [...chosen] }) },
        vaultToken.get() || null,
      ),
    onSuccess: (r) => {
      setResult(r);
      setConfirm(null);
      setChosen(new Set());
      if (r.ok) toast.success("Cleanup finished.");
      else toast.warning("Cleanup finished with problems.");
      void qc.invalidateQueries();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const clearBrowser = () => {
    const removed = clearBrowserData();
    writeStoredResult({ removed, at: new Date().toISOString() });
    window.location.reload();
  };

  return (
    <div className="space-y-4">
      <SectionCard
        icon={Trash2}
        title="Server data"
        description={`Deletes what the project has accumulated. Areas marked ${PROVIDER.cloud} are deleted from your ${PROVIDER.account} too; directory connectors, native tools and the platform's own agents stay.`}
        actions={
          <Button
            size="sm"
            variant="destructive"
            disabled={!targets.length || run.isPending}
            onClick={() => setConfirm("everything")}
          >
            Complete cleanup
          </Button>
        }
      >
        {preview.isLoading ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : preview.error ? (
          <p className="text-sm text-red-400">{errorMessage(preview.error)}</p>
        ) : (
          <div className="space-y-3">
            {!!preview.data?.busy.length && (
              <p className="rounded-md border border-amber-500/30 bg-amber-500/10 p-2 text-xs text-amber-300">
                {preview.data.busy.length} run(s) are still in progress (
                {preview.data.busy.map((b) => b.title).join(", ")}). Wait for them or stop them
                before cleaning up.
              </p>
            )}
            {groups.map((g) => (
              <div key={g}>
                <p className="mb-1 text-[11px] font-semibold text-muted-foreground uppercase">
                  {GROUP_LABEL[g] ?? g}
                </p>
                <div className="divide-y divide-border rounded-md border border-border">
                  {targets
                    .filter((t) => t.group === g)
                    .map((t) => (
                      <TargetRow
                        key={t.id}
                        target={t}
                        checked={chosen.has(t.id)}
                        onCheck={(c) =>
                          setChosen((s) => {
                            const n = new Set(s);
                            if (c) n.add(t.id);
                            else n.delete(t.id);
                            return n;
                          })
                        }
                      />
                    ))}
                </div>
              </div>
            ))}
            <div className="flex justify-end">
              <Button
                variant="destructive"
                disabled={!chosen.size || run.isPending}
                onClick={() => setConfirm("chosen")}
              >
                <Trash2 /> Delete {chosen.size || ""} selected
              </Button>
            </div>
            {result && <ResultCard result={result} targets={targets} />}
          </div>
        )}
      </SectionCard>
      <SectionCard
        icon={MonitorX}
        title="This browser's data"
        description="Chat sessions, planner history, background runs, saved run inputs and layout preferences kept in this browser."
      >
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span className="text-muted-foreground">{browserItemCount()} item(s) stored.</span>
          {browserResult && (
            <span className="text-xs text-emerald-300">
              Cleared {browserResult.removed} item(s){" "}
              {new Date(browserResult.at).toLocaleTimeString()}.
            </span>
          )}
          <Button className="ml-auto" variant="outline" onClick={() => setConfirm("browser")}>
            Clear this browser
          </Button>
        </div>
      </SectionCard>
      <ConfirmDialog
        open={confirm === "chosen" || confirm === "everything"}
        onOpenChange={(o) => !o && setConfirm(null)}
        phrase={phrase}
        busy={run.isPending}
        title={confirm === "everything" ? "Complete cleanup" : `Delete ${chosen.size} area(s)`}
        description={
          confirm === "everything"
            ? `Everything goes back to a fresh install, with the seeds restored, and marks areas deleted in ${PROVIDER.cloud} too.`
            : "The chosen areas are deleted and the built-in seeds return. This cannot be undone."
        }
        onConfirm={() => run.mutate(confirm === "everything")}
      />
      <ConfirmDialog
        open={confirm === "browser"}
        onOpenChange={(o) => !o && setConfirm(null)}
        phrase={phrase}
        busy={false}
        title="Clear this browser's data"
        description="Removes what this browser keeps for the app, then reloads the page."
        onConfirm={clearBrowser}
      />
    </div>
  );
}
