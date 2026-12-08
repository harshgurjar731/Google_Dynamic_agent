/**
 * `/industry-knowledge`: the reviewed facts about each industry, domain and subdomain that plans
 * and generated code follow. The tree node and the tab live in the URL (`?node=`, `?tab=`); the
 * filters are local. Settings are read here and changed on the Settings page.
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Archive, BookOpenCheck, CheckCircle2, FileUp, Plus, Settings2, X } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { industryApi, type IndustryItem } from "@/api/industry";
import { QK } from "@/api/queryKeys";
import {
  IndustrySourcesPanel,
  IndustryUploadDialog,
  TemplateButtons,
} from "@/components/industry/IndustryDocuments";
import {
  IndustryItemCard,
  IndustryItemDialog,
  IndustryUsageDialog,
} from "@/components/industry/IndustryItems";
import { IndustryPreviewPanel } from "@/components/industry/IndustryPreview";
import { IndustryTree } from "@/components/industry/IndustryTree";
import {
  CATEGORY,
  CATEGORY_ORDER,
  nodePath,
  SELECT_CLASS,
  STATUS_LABEL,
} from "@/components/industry/labels";
import { buildIndex } from "@/components/industry/tree";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useCan } from "@/lib/auth";

type Tab = "entries" | "documents" | "preview";
const TABS: Tab[] = ["entries", "documents", "preview"];

interface Search {
  node?: string | undefined;
  tab?: Tab | undefined;
}

export const Route = createFileRoute("/industry-knowledge")({
  head: () => ({ meta: [{ title: "Industry knowledge — Agentic AI Design Patterns" }] }),
  validateSearch: (s: Record<string, unknown>): Search => ({
    node: typeof s["node"] === "string" && s["node"] ? s["node"] : undefined,
    tab: TABS.includes(s["tab"] as Tab) ? (s["tab"] as Tab) : undefined,
  }),
  component: IndustryKnowledgePage,
});

type StatusFilter = "active" | "proposed" | "retired" | "all";
const RELATION_RANK: Record<string, number> = { exact: 0, narrower: 1, inherited: 2 };

function sortItems(items: IndustryItem[]): IndustryItem[] {
  const cat = (c: string | null | undefined) => {
    const i = CATEGORY_ORDER.indexOf(c ?? "");
    return i < 0 ? CATEGORY_ORDER.length : i;
  };
  return [...items].sort(
    (a, b) =>
      (RELATION_RANK[a.relation ?? "exact"] ?? 0) - (RELATION_RANK[b.relation ?? "exact"] ?? 0) ||
      cat(a.category) - cat(b.category) ||
      a.title.localeCompare(b.title),
  );
}

function SettingsStrip({ totals, sources }: { totals: Record<string, number>; sources: number }) {
  const config = useQuery({
    queryKey: QK.industryConfig(),
    queryFn: industryApi.config,
    staleTime: 60_000,
  });
  const s = config.data?.settings;
  const bits: string[] = s
    ? [
        s.mode === "off" ? "Planning: off" : `Planning: ${s.mode}`,
        s.in_codegen ? `Code generation: on (${s.code_items} items)` : "Code generation: off",
        `${s.pack_size} per build · ${s.view_size} per decision`,
        s.jurisdictions.length
          ? `Jurisdictions: ${s.jurisdictions.join(", ")}`
          : "All jurisdictions",
        s.include_narrower ? "Narrower nodes included" : "Narrower nodes excluded",
        s.auto_approve ? "Uploads approved automatically" : "Uploads wait for review",
      ]
    : [];
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
      {config.isLoading ? (
        <Skeleton className="h-4 w-80" />
      ) : (
        bits.map((b) => <span key={b}>{b}</span>)
      )}
      <span className="ml-auto flex flex-wrap items-center gap-3">
        <span>
          {totals["active"] ?? 0} approved · {totals["proposed"] ?? 0} waiting · {sources} document
          {sources === 1 ? "" : "s"}
        </span>
        <Link
          to="/settings"
          search={{ category: "industry" } as never}
          className="inline-flex items-center gap-1 text-primary hover:underline"
        >
          <Settings2 className="h-3.5 w-3.5" /> Settings
        </Link>
      </span>
    </div>
  );
}

function IndustryKnowledgePage() {
  const search = Route.useSearch();
  const navigate = useNavigate({ from: "/industry-knowledge" });
  const can = useCan();
  const canManage = can("knowledge.manage");
  const qc = useQueryClient();
  const node = search.node ?? null;
  const tab: Tab = search.tab ?? "entries";

  const [status, setStatus] = useState<StatusFilter>("active");
  const [category, setCategory] = useState("");
  const [text, setText] = useState("");
  const [inherit, setInherit] = useState(true);
  const [below, setBelow] = useState(true);
  const [sourceId, setSourceId] = useState<number | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [editing, setEditing] = useState<IndustryItem | null | "new">(null);
  const [usageOf, setUsageOf] = useState<IndustryItem | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);

  const config = useQuery({
    queryKey: QK.industryConfig(),
    queryFn: industryApi.config,
    staleTime: 60_000,
  });
  const tree = useQuery({ queryKey: QK.industryTree(), queryFn: industryApi.tree });
  const index = useMemo(() => buildIndex(tree.data?.nodes ?? []), [tree.data]);

  const params = {
    ...(node ? { node, inherit, below } : {}),
    ...(status === "all" ? {} : { status }),
    ...(category ? { category } : {}),
  };
  const items = useQuery({
    queryKey: QK.industryItems(params),
    queryFn: () => industryApi.items(params),
  });

  const shown = useMemo(() => {
    const q = text.trim().toLowerCase();
    return sortItems(
      (items.data?.items ?? []).filter(
        (i) =>
          (sourceId === null || i.source_id === sourceId) &&
          (!q ||
            i.title.toLowerCase().includes(q) ||
            i.body.toLowerCase().includes(q) ||
            (i.tags ?? []).some((t) => t.toLowerCase().includes(q))),
      ),
    );
  }, [items.data, text, sourceId]);

  const setSearch = (patch: Partial<Search>) =>
    void navigate({ search: (prev: Search) => ({ ...prev, ...patch }), replace: true });
  const selectNode = (id: string | null) => {
    setSelected(new Set());
    setSearch({ node: id ?? undefined });
  };
  const showDocumentItems = (id: number) => {
    setSelected(new Set());
    setSourceId(id);
    setStatus("all");
    setCategory("");
    setText("");
    setSearch({ node: undefined, tab: "entries" });
  };

  const bulk = useMutation({
    mutationFn: (to: "active" | "retired") => industryApi.setStatus([...selected], to),
    onSuccess: async (r) => {
      toast.success(
        `${r.changed} entr${r.changed === 1 ? "y" : "ies"} ${r.status === "active" ? "approved" : "retired"}${r.skipped ? `, ${r.skipped} skipped` : ""}.`,
      );
      setSelected(new Set());
      await qc.invalidateQueries({ queryKey: QK.industry() });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const allChecked = shown.length > 0 && shown.every((i) => selected.has(i.id));
  const toggle = (id: number, on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Knowledge"
        title="Industry knowledge"
        description="Reviewed facts about each industry, domain and subdomain — regulations, rules, risks, standards and practices. Plans and generated code follow the approved ones."
        actions={
          canManage && (
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" onClick={() => setUploadOpen(true)}>
                <FileUp /> Upload document
              </Button>
              <Button onClick={() => setEditing("new")}>
                <Plus /> New entry
              </Button>
            </div>
          )
        }
      />
      <SettingsStrip totals={tree.data?.totals ?? {}} sources={tree.data?.sources ?? 0} />

      <div className="grid gap-5 lg:grid-cols-[300px_1fr]">
        <aside className="flex max-h-[70vh] flex-col self-start overflow-hidden rounded-lg border border-border bg-card p-2 lg:max-h-[calc(100vh-6rem)]">
          {tree.isLoading ? (
            <Skeleton className="h-64" />
          ) : tree.error ? (
            <ErrorState error={tree.error} onRetry={() => void tree.refetch()} />
          ) : index.roots.length === 0 ? (
            <EmptyState
              icon={<BookOpenCheck />}
              title="No industries yet"
              description="The industry tree is empty."
            />
          ) : (
            <IndustryTree index={index} selected={node} onSelect={selectNode} />
          )}
        </aside>

        <Tabs
          value={tab}
          onValueChange={(v) => setSearch({ tab: v === "entries" ? undefined : (v as Tab) })}
        >
          <TabsList>
            <TabsTrigger value="entries">Entries</TabsTrigger>
            <TabsTrigger value="documents">Documents</TabsTrigger>
            <TabsTrigger value="preview">Planning preview</TabsTrigger>
          </TabsList>

          <TabsContent value="entries" className="mt-4 space-y-3">
            {node && <p className="text-sm font-medium">{nodePath(index.byId, node)}</p>}
            <div className="flex flex-wrap items-center gap-2">
              <select
                className={SELECT_CLASS}
                value={status}
                onChange={(e) => setStatus(e.target.value as StatusFilter)}
              >
                <option value="active">{STATUS_LABEL["active"]}</option>
                <option value="proposed">{STATUS_LABEL["proposed"]}</option>
                <option value="retired">{STATUS_LABEL["retired"]}</option>
                <option value="all">All</option>
              </select>
              <select
                className={SELECT_CLASS}
                value={category}
                onChange={(e) => setCategory(e.target.value)}
              >
                <option value="">Every category</option>
                {CATEGORY_ORDER.map((c) => (
                  <option key={c} value={c}>
                    {CATEGORY[c]?.label ?? c}
                  </option>
                ))}
              </select>
              <Input
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="Search"
                className="h-8 w-48"
              />
              {node && (
                <>
                  <label className="flex items-center gap-1.5 text-xs">
                    <input
                      type="checkbox"
                      checked={inherit}
                      onChange={(e) => setInherit(e.target.checked)}
                    />{" "}
                    Inherit from above
                  </label>
                  <label className="flex items-center gap-1.5 text-xs">
                    <input
                      type="checkbox"
                      checked={below}
                      onChange={(e) => setBelow(e.target.checked)}
                    />{" "}
                    Filed below
                  </label>
                </>
              )}
              {sourceId !== null && (
                <button
                  type="button"
                  onClick={() => setSourceId(null)}
                  className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-xs text-primary"
                >
                  Document #{sourceId} <X className="h-3 w-3" />
                </button>
              )}
              <span className="ml-auto">
                <TemplateButtons node={node} />
              </span>
            </div>

            {canManage && shown.length > 0 && (
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <label className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={allChecked}
                    onChange={(e) =>
                      setSelected(e.target.checked ? new Set(shown.map((i) => i.id)) : new Set())
                    }
                  />
                  Select all ({shown.length})
                </label>
                {selected.size > 0 && (
                  <>
                    <span className="text-muted-foreground">{selected.size} selected</span>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={bulk.isPending}
                      onClick={() => bulk.mutate("active")}
                    >
                      <CheckCircle2 /> Approve
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={bulk.isPending}
                      onClick={() => bulk.mutate("retired")}
                    >
                      <Archive /> Retire
                    </Button>
                  </>
                )}
              </div>
            )}

            {items.isLoading ? (
              <Skeleton className="h-64" />
            ) : items.error ? (
              <ErrorState error={items.error} onRetry={() => void items.refetch()} />
            ) : shown.length === 0 ? (
              <EmptyState
                icon={<BookOpenCheck />}
                title="No entries here"
                description={
                  canManage
                    ? "Add an entry, or upload a document and approve what is read from it."
                    : "Nothing matches these filters."
                }
              />
            ) : (
              <div className="space-y-2">
                {shown.map((i) => (
                  <IndustryItemCard
                    key={i.id}
                    item={i}
                    checked={selected.has(i.id)}
                    onCheck={(v) => toggle(i.id, v)}
                    onEdit={() => setEditing(i)}
                    onUsage={() => setUsageOf(i)}
                  />
                ))}
              </div>
            )}
          </TabsContent>

          <TabsContent value="documents" className="mt-4">
            <IndustrySourcesPanel index={index} onShowItems={showDocumentItems} />
          </TabsContent>

          <TabsContent value="preview" className="mt-4">
            <IndustryPreviewPanel
              index={index}
              enabled={(config.data?.settings.mode ?? "off") !== "off"}
            />
          </TabsContent>
        </Tabs>
      </div>

      <IndustryItemDialog
        open={editing !== null}
        onOpenChange={(o) => !o && setEditing(null)}
        index={index}
        item={editing === "new" ? null : editing}
        defaultNode={node}
      />
      <IndustryUsageDialog item={usageOf} onOpenChange={(o) => !o && setUsageOf(null)} />
      <IndustryUploadDialog
        open={uploadOpen}
        onOpenChange={setUploadOpen}
        index={index}
        config={config.data}
        defaultNode={node}
      />
    </div>
  );
}
