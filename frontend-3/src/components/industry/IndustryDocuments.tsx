/**
 * Uploading industry documents and listing the ones read so far. A .json/.yaml/.csv in the
 * template shape is imported exactly, as approved; anything else is read and distilled into
 * items that wait for review (unless auto-approve is on).
 */
import { useEffect, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileText, Filter, Loader2, RefreshCw, Trash2, Upload } from "lucide-react";
import { toast } from "sonner";

import { downloadFrom, errorMessage } from "@/api/client";
import { industryApi, type IndustryConfig, type IndustryDistillResult } from "@/api/industry";
import { QK } from "@/api/queryKeys";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

import { NodeSelect, type TreeIndex } from "./IndustryTree";
import { nodePath, STATUS_TONE } from "./labels";

export function TemplateButtons({ node }: { node?: string | null | undefined }) {
  const get = (format: string) =>
    void downloadFrom(
      industryApi.templateUrl(format, node ?? undefined),
      `industry-pack.${format}`,
    ).catch((e) => toast.error(errorMessage(e)));
  return (
    <div className="flex flex-wrap items-center gap-1">
      <span className="text-xs text-muted-foreground">Template:</span>
      {["json", "yaml", "csv"].map((f) => (
        <Button
          key={f}
          size="sm"
          variant="ghost"
          className="h-7 px-2 text-xs"
          onClick={() => get(f)}
        >
          <Download className="h-3 w-3" /> {f.toUpperCase()}
        </Button>
      ))}
    </div>
  );
}

function resultToast(r: IndustryDistillResult, autoApprove: boolean) {
  if (!r.created) {
    toast.warning("Nothing was extracted.", {
      description: (r.notes ?? []).join(" ") || undefined,
    });
    return;
  }
  const verb = r.pack ? "imported" : "extracted";
  const wait = r.pack ? "approved" : autoApprove ? "approved" : "waiting for review";
  toast.success(`${r.created} fact(s) ${verb} — ${wait}.`, {
    description: (r.notes ?? []).join(" ") || undefined,
  });
}

export function IndustryUploadDialog({
  open,
  onOpenChange,
  index,
  config,
  defaultNode,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  index: TreeIndex;
  config: IndustryConfig | undefined;
  defaultNode?: string | null | undefined;
}) {
  const qc = useQueryClient();
  const [node, setNode] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [tab, setTab] = useState("file");
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [progress, setProgress] = useState(0);
  useEffect(() => {
    if (!open) return;
    setNode(defaultNode ?? null);
    setTitle("");
    setJurisdiction("");
    setFile(null);
    setUrl("");
    setText("");
    setProgress(0);
  }, [open, defaultNode]);

  const maxMb = config?.settings.source_max_mb ?? 25;
  const upload = useMutation({
    mutationFn: () =>
      industryApi.addSource(
        {
          concept_id: node!,
          ...(tab === "file" && file ? { file } : {}),
          ...(tab === "url" ? { url: url.trim() } : {}),
          ...(tab === "text" ? { text } : {}),
          ...(title.trim() ? { title: title.trim() } : {}),
          ...(jurisdiction.trim() ? { jurisdiction: jurisdiction.trim() } : {}),
        },
        setProgress,
      ),
    onSuccess: (r) => {
      resultToast(r, !!config?.settings.auto_approve);
      void qc.invalidateQueries({ queryKey: QK.industry() });
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const ready =
    !!node &&
    (tab === "file"
      ? !!file && file.size <= maxMb * 1024 * 1024
      : tab === "url"
        ? /^https?:\/\//.test(url.trim())
        : text.trim().length > 20);
  const what = config?.what_to_upload;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="custom-scrollbar max-h-[90vh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Add industry knowledge</DialogTitle>
          <DialogDescription>
            Read a source into facts for one part of the industry tree.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-5 md:grid-cols-[1fr_240px]">
          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label>Applies to</Label>
              <NodeSelect index={index} value={node} onChange={setNode} />
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label>Title</Label>
                <Input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="From the file or page"
                />
              </div>
              <div className="space-y-1.5">
                <Label>Jurisdiction</Label>
                <Input
                  value={jurisdiction}
                  onChange={(e) => setJurisdiction(e.target.value)}
                  placeholder="global"
                />
              </div>
            </div>
            <Tabs value={tab} onValueChange={setTab}>
              <TabsList>
                <TabsTrigger value="file">File</TabsTrigger>
                <TabsTrigger value="url">URL</TabsTrigger>
                <TabsTrigger value="text">Text</TabsTrigger>
              </TabsList>
              <TabsContent value="file" className="pt-2">
                <Input type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
                <p className="mt-1 text-[11px] text-muted-foreground">Up to {maxMb} MB.</p>
                {file && file.size > maxMb * 1024 * 1024 && (
                  <p className="text-[11px] text-red-300">
                    {file.name} is larger than {maxMb} MB.
                  </p>
                )}
              </TabsContent>
              <TabsContent value="url" className="pt-2">
                <Input
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder="https://…"
                />
              </TabsContent>
              <TabsContent value="text" className="pt-2">
                <Textarea rows={8} value={text} onChange={(e) => setText(e.target.value)} />
              </TabsContent>
            </Tabs>
            <TemplateButtons node={node} />
          </div>
          {what && (
            <aside className="space-y-3 rounded-lg border border-border bg-muted/20 p-3 text-xs">
              <div>
                <p className="mb-1 font-medium">What to upload</p>
                <ul className="list-disc space-y-0.5 pl-4 text-muted-foreground">
                  {what.accepted.map((a) => (
                    <li key={a}>{a}</li>
                  ))}
                </ul>
              </div>
              <div>
                <p className="mb-1 font-medium">What belongs elsewhere</p>
                <ul className="space-y-1 text-muted-foreground">
                  {what.elsewhere.map((x) => (
                    <li key={x.kind}>
                      {x.path === "/processes" ? (
                        <Link to="/processes" className="text-primary underline">
                          {x.where}
                        </Link>
                      ) : x.path === "/knowledge" ? (
                        <Link to="/knowledge" className="text-primary underline">
                          {x.where}
                        </Link>
                      ) : (
                        <span className="text-foreground">{x.where}</span>
                      )}
                      : {x.why}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <p className="mb-1 font-medium">Formats</p>
                <p className="text-muted-foreground">{what.formats.join(", ")}.</p>
                <p className="mt-1 text-muted-foreground">
                  At most {what.max_excerpts} excerpts are distilled per source.
                </p>
              </div>
            </aside>
          )}
        </div>
        {upload.isPending && progress > 0 && progress < 1 && (
          <p className="text-xs text-muted-foreground">Uploading… {Math.round(progress * 100)}%</p>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={() => upload.mutate()} disabled={!ready || upload.isPending}>
            {upload.isPending ? <Loader2 className="animate-spin" /> : <Upload />} Read it
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function IndustrySourcesPanel({
  index,
  onShowItems,
}: {
  index: TreeIndex;
  onShowItems: (sourceId: number) => void;
}) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: QK.industrySources(), queryFn: industryApi.sources });
  const reread = useMutation({
    mutationFn: (id: number) => industryApi.redistill(id),
    onSuccess: (r) => {
      resultToast(r, false);
      void qc.invalidateQueries({ queryKey: QK.industry() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (id: number) => industryApi.removeSource(id, true),
    onSuccess: () => {
      toast.success("Source deleted with its items");
      void qc.invalidateQueries({ queryKey: QK.industry() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (q.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  const sources = q.data?.sources ?? [];
  if (!sources.length) return <p className="text-sm text-muted-foreground">No sources read yet.</p>;
  return (
    <ul className="space-y-1.5">
      {sources.map((s) => (
        <li
          key={s.id}
          className="flex flex-wrap items-start gap-3 rounded-lg border border-border px-3 py-2"
        >
          <FileText className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium">{s.title || s.filename || s.url}</p>
            <p className="text-[11px] text-muted-foreground">
              {nodePath(index.byId, s.concept_id)} · {s.source_type ?? "file"} · {s.item_count ?? 0}{" "}
              item(s) · <CreatedAt value={s.created_at} />
            </p>
            {s.message && <p className="text-[11px] text-muted-foreground">{s.message}</p>}
          </div>
          <span
            className={cn(
              "rounded px-1.5 py-px text-[10px]",
              s.status === "failed"
                ? "bg-red-500/15 text-red-300"
                : (STATUS_TONE[s.status ?? ""] ?? "bg-muted text-muted-foreground"),
            )}
          >
            {s.status}
          </span>
          <div className="flex gap-0.5">
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7"
              title="Items"
              onClick={() => onShowItems(s.id)}
            >
              <Filter />
            </Button>
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7"
              title="Read again"
              disabled={reread.isPending}
              onClick={() => reread.mutate(s.id)}
            >
              <RefreshCw
                className={cn(reread.isPending && reread.variables === s.id && "animate-spin")}
              />
            </Button>
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7"
              title="Delete"
              onClick={() => remove.mutate(s.id)}
            >
              <Trash2 />
            </Button>
          </div>
        </li>
      ))}
    </ul>
  );
}
