/**
 * One node of the template map: what applies there, in one sentence, and the one or two things to
 * do about it. A new default template marks the documents that used the old one as stale.
 */
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Loader2, RotateCcw, Trash2, Upload } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { processesApi, type ProcessTemplate } from "@/api/processes";
import { QK } from "@/api/queryKeys";
import { TemplateDownloadMenu } from "@/components/processes/shared";
import { Button } from "@/components/ui/button";

import { find, inheritors, LEVEL_LABEL, type MapNode } from "./model";
import { UploadTemplateDialog } from "./UploadTemplateDialog";

export const staleNote = (revalidated: number | undefined) =>
  revalidated
    ? ` ${revalidated} document(s) were checked again; ones that no longer fit are marked stale.`
    : "";

export function TemplateDetail({
  map,
  node,
  onJump,
}: {
  map: MapNode;
  node: MapNode;
  onJump: (key: string) => void;
}) {
  const qc = useQueryClient();
  const [upload, setUpload] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const scope = node.conceptId ?? "global";
  const applied = useQuery({
    queryKey: ["processes", "template-for", scope],
    queryFn: () => processesApi.templateFor(scope),
  });
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["processes"] });
    void qc.invalidateQueries({ queryKey: QK.ontology() });
  };
  const run = async (label: string, fn: () => Promise<string>) => {
    setBusy(label);
    try {
      toast.success(await fn());
      refresh();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };
  const fromNode = node.from === node.key ? null : find(map, node.from);
  const t = node.applies;
  const versions: ProcessTemplate[] = applied.data?.own_versions ?? [];
  const followers = node.own ? inheritors(node) : [];

  return (
    <div className="space-y-4">
      <div>
        <p className="text-xs text-muted-foreground">{LEVEL_LABEL[node.level]}</p>
        <h3 className="text-lg font-semibold">{node.label}</h3>
      </div>
      <p className="text-sm">
        {t ? (
          <>
            Documents here are checked against{" "}
            <span className="font-medium">
              “{t.name}” v{t.version}
            </span>
            {node.own ? (
              ", set on this node."
            ) : fromNode ? (
              <>
                , inherited from{" "}
                <button type="button" className="underline" onClick={() => onJump(fromNode.key)}>
                  {fromNode.label}
                </button>
                .
              </>
            ) : (
              ", the global default."
            )}
          </>
        ) : (
          "No template applies here yet."
        )}
      </p>
      {followers.length > 0 && (
        <p className="text-xs text-muted-foreground">
          {followers.length} node(s) below inherit it.
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={() => setUpload(true)}>
          <Upload /> {node.own ? "Upload a new version" : `Set a template on ${node.label}`}
        </Button>
        {node.own && node.conceptId && (
          <Button
            size="sm"
            variant="outline"
            disabled={!!busy}
            onClick={() =>
              void run("clear", async () => {
                const r = await processesApi.clearScope(node.conceptId!);
                return `${node.label} now inherits ${r.now.name} v${r.now.version}.${staleNote(r.revalidated)}`;
              })
            }
          >
            {busy === "clear" ? <Loader2 className="animate-spin" /> : <RotateCcw />} Inherit
            instead
          </Button>
        )}
        <TemplateDownloadMenu conceptId={scope} />
      </div>
      {versions.length > 0 && (
        <div>
          <p className="mb-1 text-xs font-semibold text-muted-foreground uppercase">
            Versions set here
          </p>
          <ul className="divide-y divide-border rounded-md border border-border text-sm">
            {versions.map((v) => (
              <li key={v.id ?? "builtin"} className="flex items-center gap-2 px-3 py-1.5">
                <span className="flex-1 truncate">
                  {v.name} <span className="text-xs text-muted-foreground">v{v.version}</span>
                </span>
                {v.is_default ? (
                  <span className="inline-flex items-center gap-1 text-xs text-emerald-300">
                    <CheckCircle2 className="h-3.5 w-3.5" /> in use
                  </span>
                ) : (
                  v.id != null && (
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7"
                      disabled={!!busy}
                      onClick={() =>
                        void run(`use-${v.id}`, async () => {
                          const r = await processesApi.makeDefault(v.id!);
                          return `${node.label} now uses v${v.version}.${staleNote(r.revalidated)}`;
                        })
                      }
                    >
                      Use this version
                    </Button>
                  )
                )}
                {!v.builtin && !v.is_default && v.id != null && (
                  <Button
                    size="icon"
                    variant="ghost"
                    className="h-7 w-7"
                    aria-label="Delete version"
                    disabled={!!busy}
                    onClick={() =>
                      window.confirm(`Delete ${v.name} v${v.version}?`) &&
                      void run(`del-${v.id}`, async () => {
                        await processesApi.deleteTemplate(v.id!);
                        return "Version deleted.";
                      })
                    }
                  >
                    <Trash2 />
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      <UploadTemplateDialog
        open={upload}
        onOpenChange={setUpload}
        conceptId={node.conceptId}
        scopeLabel={node.label}
      />
    </div>
  );
}
