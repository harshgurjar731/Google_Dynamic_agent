/**
 * The credentials a hand-picked set of tools will read, and whether each reaches them. For forms
 * that attach tools directly (Create agent in the builder, an agent's equipped tools), where no
 * build runs the prerequisite check. A missing credential can be added to the vault in place.
 */
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, KeyRound, Loader2, Plus } from "lucide-react";

import { vaultApi } from "@/api/vault";
import { Button } from "@/components/ui/button";

import { VaultSecretDialog } from "./VaultSecretDialog";

interface Requirement {
  tools: Array<{
    tool: string;
    known: boolean;
    secrets: Array<{
      name: string;
      source: "vault" | "environment" | null;
      reason?: string | null;
      label?: string | null;
    }>;
  }>;
  missing: string[];
}

export function ToolCredentialsCheck({ tools }: { tools: string[] }) {
  const qc = useQueryClient();
  const key = ["vault", "tool-requirements", [...tools].sort().join(",")];
  const q = useQuery({
    queryKey: key,
    queryFn: () => vaultApi.toolRequirements(tools) as Promise<unknown> as Promise<Requirement>,
    enabled: tools.length > 0,
  });
  const [adding, setAdding] = useState<string | null>(null);
  if (!tools.length) return null;
  if (q.isLoading)
    return (
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Loader2 className="h-3 w-3 animate-spin" /> Checking the tools’ credentials…
      </p>
    );
  const rows = (q.data?.tools ?? []).filter((t) => t.secrets.length);
  if (!rows.length) return null;
  return (
    <div className="space-y-1.5 rounded-md border border-border p-2.5 text-xs">
      <p className="flex items-center gap-1.5 font-medium">
        <KeyRound className="h-3.5 w-3.5" /> Credentials these tools read
      </p>
      {rows.map((t) => (
        <div key={t.tool}>
          <p className="font-mono text-[11px] text-muted-foreground">{t.tool}</p>
          {t.secrets.map((s) => (
            <div key={s.name} className="flex items-center gap-2 pl-2">
              {s.source ? (
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
              ) : (
                <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />
              )}
              <span className="font-mono">{s.name}</span>
              <span className="text-muted-foreground">
                {s.source ? `from the ${s.source}` : (s.reason ?? "missing")}
              </span>
              {!s.source && (
                <Button
                  size="sm"
                  variant="ghost"
                  className="ml-auto h-6 px-2 text-xs"
                  onClick={() => setAdding(s.name)}
                >
                  <Plus className="h-3 w-3" /> Add
                </Button>
              )}
            </div>
          ))}
        </div>
      ))}
      <VaultSecretDialog
        open={!!adding}
        onOpenChange={(o) => !o && setAdding(null)}
        preset={{ name: adding ?? "", origin: "tool" }}
        onSaved={() => void qc.invalidateQueries({ queryKey: ["vault"] })}
      />
    </div>
  );
}
