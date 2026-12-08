/**
 * Knowledge sources: any file, a URL or pasted text. Each is read (Document AI for PDFs, scans and
 * Office files), distilled into short items, embedded and checked against existing guidance; the
 * items then wait for review.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Loader2, RefreshCw, Trash2, Upload } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { knowledgeApi } from "@/api/knowledge";
import { CreatedAt } from "@/components/shared/CreatedAt";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";

export function SourcesPanel() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["knowledge", "sources"], queryFn: knowledgeApi.sources });
  const [tab, setTab] = useState("file");
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [title, setTitle] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["knowledge"] });

  const add = useMutation({
    mutationFn: () =>
      knowledgeApi.addSource({
        ...(tab === "file" && file ? { file } : {}),
        ...(tab === "url" ? { url: url.trim() } : {}),
        ...(tab === "text" ? { text } : {}),
        ...(title.trim() ? { title: title.trim() } : {}),
      }),
    onSuccess: (r) => {
      toast.success(`${r.created} item(s) distilled`, {
        description: (r.notes ?? []).join(" ") || undefined,
      });
      setFile(null);
      setUrl("");
      setText("");
      setTitle("");
      void refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const redistill = useMutation({
    mutationFn: (id: number) => knowledgeApi.redistill(id),
    onSuccess: (r) => {
      toast.success(`${r.created} item(s) distilled again`);
      void refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (s: { id: number; items: number }) =>
      knowledgeApi.removeSource(s.id, true).then(() => s.items),
    onSuccess: (n) => {
      toast.success(`Source deleted with ${n} item(s)`);
      void refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const ready =
    tab === "file"
      ? !!file
      : tab === "url"
        ? /^https?:\/\//.test(url.trim())
        : text.trim().length > 20;

  return (
    <div className="space-y-4">
      <div className="space-y-2 rounded-lg border border-border p-3">
        <Tabs value={tab} onValueChange={setTab}>
          <TabsList>
            <TabsTrigger value="file">File</TabsTrigger>
            <TabsTrigger value="url">URL</TabsTrigger>
            <TabsTrigger value="text">Text</TabsTrigger>
          </TabsList>
          <TabsContent value="file" className="pt-2">
            <Input type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </TabsContent>
          <TabsContent value="url" className="pt-2">
            <Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…" />
          </TabsContent>
          <TabsContent value="text" className="pt-2">
            <Textarea rows={6} value={text} onChange={(e) => setText(e.target.value)} />
          </TabsContent>
        </Tabs>
        <div className="flex gap-2">
          <Input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Title (optional)"
          />
          <Button onClick={() => add.mutate()} disabled={!ready || add.isPending}>
            {add.isPending ? <Loader2 className="animate-spin" /> : <Upload />} Read and distill
          </Button>
        </div>
      </div>
      {q.isLoading ? (
        <Loader2 className="h-4 w-4 animate-spin" />
      ) : (
        <ul className="space-y-1.5">
          {(q.data?.sources ?? []).map((s) => (
            <li
              key={s.id}
              className="flex items-start gap-3 rounded-lg border border-border px-3 py-2"
            >
              <FileText className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">{s.title || s.filename || s.url}</p>
                <p className="text-[11px] text-muted-foreground">
                  {s.status} · {s.item_count ?? 0} item(s) · <CreatedAt value={s.created_at} />
                </p>
                {s.message && <p className="text-[11px] text-muted-foreground">{s.message}</p>}
              </div>
              <Button
                size="icon"
                variant="ghost"
                className="h-7 w-7"
                title="Distill again"
                onClick={() => redistill.mutate(s.id)}
              >
                <RefreshCw />
              </Button>
              <Button
                size="icon"
                variant="ghost"
                className="h-7 w-7"
                title="Delete"
                onClick={() => remove.mutate({ id: s.id, items: s.item_count ?? 0 })}
              >
                <Trash2 />
              </Button>
            </li>
          ))}
          {q.isSuccess && !q.data.sources.length && (
            <li className="text-sm text-muted-foreground">No sources yet.</li>
          )}
        </ul>
      )}
    </div>
  );
}
