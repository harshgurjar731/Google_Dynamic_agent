/**
 * `/settings`: every configurable value of the backend and the Tool Service, by category, with
 * search ("/" focuses it, Escape clears it), a draft that is saved in one request, reset, and the
 * Vertex AI model catalog (refresh and review). The category is kept in `?category=`.
 *
 * Platform settings are changed by platform admins only (the API agrees): without an admin session
 * the page is read-only and the root shows a banner. Tool safety, Vault and process templates
 * follow the workspace role in their own panels.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import {
  Building2,
  Cpu,
  FileStack,
  LayoutDashboard,
  Loader2,
  Lock,
  Palette,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Server,
  Settings2,
  ShieldCheck,
  Sparkles,
  Trash2,
  Undo2,
  type LucideIcon,
} from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { QK } from "@/api/queryKeys";
import {
  settingsApi,
  type RefreshReport,
  type SettingItem,
  type SettingSection,
  type SettingTarget,
} from "@/api/settings";
import { CleanupPanel } from "@/components/settings/CleanupPanel";
import {
  ModelCatalogBrowser,
  ModelUsageMap,
  RefreshReportCard,
} from "@/components/settings/ModelPanels";
import { NavLayoutEditor } from "@/components/settings/NavLayoutEditor";
import { ProcessTemplatesPanel } from "@/components/settings/ProcessTemplatesPanel";
import { SettingTile } from "@/components/settings/SettingControls";
import {
  draftKey,
  formatWhen,
  indexCatalog,
  matchesQuery,
  sameValue,
  splitDraftKey,
} from "@/components/settings/settingsModel";
import { ToolSafetyPanel } from "@/components/settings/ToolSafetyPanel";
import { VaultPanel } from "@/components/settings/VaultPanel";
import { PageHeader } from "@/components/shared/PageHeader";
import { SectionCard } from "@/components/shared/SectionCard";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorState } from "@/components/ui/ErrorState";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuthSession } from "@/lib/auth";
import { PROVIDER } from "@/lib/provider";
import { cn } from "@/lib/utils";

const VERTEX = "Vertex AI";

interface Category {
  id: string;
  label: string;
  icon: LucideIcon;
  description: string;
}

const CATEGORIES: Category[] = [
  {
    id: "overview",
    label: "Overview",
    icon: LayoutDashboard,
    description: "Where the platform stands, and what was changed from the defaults.",
  },
  {
    id: "models",
    label: "AI models",
    icon: Cpu,
    description: `Which ${PROVIDER.models} models each job uses, checked against the live ${VERTEX} model catalog.`,
  },
  {
    id: "tool_service",
    label: "Tool Service",
    icon: Server,
    description: "The service that builds, tests and runs generated tools.",
  },
  {
    id: "platform",
    label: "Platform",
    icon: Settings2,
    description: `${PROVIDER.cloud}, orchestration, ${PROVIDER.workflows}, documents, safety and observability.`,
  },
  {
    id: "process",
    label: "Process knowledge",
    icon: FileStack,
    description:
      "How process documents and guidance reach planning, and the templates documents follow.",
  },
  {
    id: "industry",
    label: "Industry knowledge",
    icon: Building2,
    description:
      "How industry knowledge is used in planning and code, and how sources are distilled.",
  },
  {
    id: "safety",
    label: "Tool safety",
    icon: ShieldCheck,
    description: "What generated tool code may do.",
  },
  {
    id: "vault",
    label: "Vault & prerequisites",
    icon: Lock,
    description: "Secrets, and what a build asks for before it runs.",
  },
  {
    id: "frontend",
    label: "Frontend & design",
    icon: Palette,
    description: "Colours, fonts, navigation and behaviour of this interface.",
  },
  {
    id: "cleanup",
    label: "Cleanup",
    icon: Trash2,
    description: "Delete what the platform has accumulated.",
  },
];
const CATEGORY_IDS = CATEGORIES.map((c) => c.id);

export const Route = createFileRoute("/settings")({
  head: () => ({ meta: [{ title: "Settings — Agentic AI Design Patterns" }] }),
  validateSearch: (s: Record<string, unknown>): { category?: string | undefined } => ({
    category:
      typeof s["category"] === "string" && CATEGORY_IDS.includes(s["category"])
        ? s["category"]
        : undefined,
  }),
  component: SettingsPage,
});

type Draft = Record<string, unknown>;

/** JSON settings are edited as text; send them parsed when they parse. */
function outgoing(item: SettingItem | undefined, v: unknown): unknown {
  if (item?.type !== "json" || typeof v !== "string") return v;
  if (!v.trim()) return v;
  try {
    return JSON.parse(v) as unknown;
  } catch {
    return v;
  }
}

function Kpi({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="rounded-xl border border-border bg-card/60 p-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      {hint && <p className="mt-1 text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

function Panel({ section, children }: { section: SettingSection; children: ReactNode }) {
  return (
    <section className="space-y-3 rounded-xl border border-border bg-card/40 p-4">
      <div>
        <h3 className="font-semibold">{section.title}</h3>
        {section.description && (
          <p className="text-xs text-muted-foreground">{section.description}</p>
        )}
      </div>
      <div className="grid gap-3 xl:grid-cols-2">{children}</div>
    </section>
  );
}

function StatusStrip({
  toolService,
  catalogFetched,
  restart,
}: {
  toolService: { reachable: boolean; error: string | null; url: string };
  catalogFetched: string | null;
  restart: boolean;
}) {
  return (
    <div className="flex flex-wrap gap-x-5 gap-y-1 rounded-lg border border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
      <span className="flex items-center gap-1.5">
        <span
          className={cn(
            "h-2 w-2 rounded-full",
            toolService.reachable ? "bg-emerald-400" : "bg-red-400",
          )}
        />
        Tool Service{" "}
        {toolService.reachable
          ? "reachable"
          : `unreachable${toolService.error ? ` — ${toolService.error}` : ""}`}
      </span>
      <span>
        Live list from {VERTEX} — fetched {formatWhen(catalogFetched)}
      </span>
      {restart && <span className="text-amber-300">Some changes apply after a restart</span>}
    </div>
  );
}

function SettingsPage() {
  const qc = useQueryClient();
  const navigate = useNavigate({ from: "/settings" });
  const { category } = Route.useSearch();
  const active = category ?? "overview";
  const session = useAuthSession();
  const canEdit = !!session.data?.admin;
  const q = useQuery({ queryKey: QK.settings(), queryFn: settingsApi.get });
  const catalog = useQuery({
    queryKey: QK.modelCatalog(),
    queryFn: settingsApi.catalog,
    staleTime: 60_000,
  });
  const catIndex = useMemo(() => indexCatalog(catalog.data?.models), [catalog.data]);
  const [draft, setDraft] = useState<Draft>({});
  const [query, setQuery] = useState("");
  const [confirmAll, setConfirmAll] = useState(false);
  const [report, setReport] = useState<RefreshReport | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  // "/" focuses the search, Escape clears it.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing =
        e.target instanceof HTMLElement &&
        (e.target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName));
      if (e.key === "/" && !typing) {
        e.preventDefault();
        searchRef.current?.focus();
      } else if (e.key === "Escape" && document.activeElement === searchRef.current) {
        setQuery("");
        searchRef.current?.blur();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const sections = useMemo(() => q.data?.sections ?? [], [q.data]);
  const items = useMemo(() => {
    const m = new Map<string, SettingItem>();
    for (const s of sections) for (const it of s.settings) m.set(draftKey(it.target, it.key), it);
    return m;
  }, [sections]);
  const changes = Object.entries(draft).filter(([k, v]) => {
    const it = items.get(k);
    return it && !sameValue(v, it.value);
  });

  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: QK.settings() }),
      qc.invalidateQueries({ queryKey: QK.publicConfig() }),
    ]);
  const save = useMutation({
    mutationFn: () => {
      const body: { backend: Record<string, unknown>; tool_service: Record<string, unknown> } = {
        backend: {},
        tool_service: {},
      };
      for (const [k, v] of changes) {
        const { target, key } = splitDraftKey(k);
        body[target][key] = outgoing(items.get(k), v);
      }
      return settingsApi.update(body);
    },
    onSuccess: async (r) => {
      const n = r.changed.backend.length + r.changed.tool_service.length;
      toast.success(`Saved ${n} setting(s)`);
      setDraft({});
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const reset = useMutation({
    mutationFn: (body: { target?: SettingTarget; section?: string; keys?: string[] }) =>
      settingsApi.reset(body),
    onSuccess: async (r) => {
      const n = r.reset.backend.length + r.reset.tool_service.length;
      toast.success(n ? `Reset ${n} setting(s) to default` : "Nothing to reset");
      setDraft({});
      setConfirmAll(false);
      await refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const refreshModels = useMutation({
    mutationFn: settingsApi.refreshModels,
    onSuccess: async (r) => {
      setReport(r);
      await Promise.all([qc.invalidateQueries({ queryKey: QK.modelCatalog() }), refresh()]);
      const count = (await settingsApi.catalog().catch(() => null))?.model_count;
      toast.success(`Model list refreshed — ${count ?? "?"} models`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const review = useMutation({
    mutationFn: () => settingsApi.reviewModels(false),
    onSuccess: (r) => {
      const fixable = r.issues.filter((i) => i.replacement);
      if (!r.issues.length) toast.success("Every model setting is in the catalog and current.");
      for (const i of fixable) {
        const k = draftKey(i.target, i.key);
        const it = items.get(k);
        const current = draft[k] ?? it?.value;
        // A model list swaps only the flagged entry.
        const next = Array.isArray(current)
          ? current.map((m) => (m === i.model ? i.replacement : m))
          : i.replacement;
        setDraft((d) => ({ ...d, [k]: next }));
        toast.info(`${i.label} set to ${i.replacement} — save to apply`);
      }
      for (const i of r.issues.filter((x) => !x.replacement))
        toast.warning(`${i.label}: ${i.message ?? i.status}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const tile = (s: SettingSection, it: SettingItem) => {
    const k = draftKey(it.target, it.key);
    const value = k in draft ? draft[k] : it.value;
    const editable = canEdit && it.editable;
    if (it.key === "UI_NAV_LAYOUT" && editable)
      return (
        <div key={k} className="xl:col-span-2">
          <SettingTile
            item={it}
            value={value}
            onChange={(v) => setDraft((d) => ({ ...d, [k]: v }))}
            catalog={catIndex}
          />
          <div className="mt-2">
            <NavLayoutEditor
              value={typeof value === "string" ? value : JSON.stringify(value ?? "")}
              onChange={(v) => setDraft((d) => ({ ...d, [k]: v }))}
            />
          </div>
        </div>
      );
    return (
      <div key={k} className={cn(!editable && "pointer-events-none opacity-80")}>
        <SettingTile
          item={it}
          value={value}
          onChange={(v) => setDraft((d) => ({ ...d, [k]: v }))}
          onReset={editable ? () => reset.mutate({ target: it.target, keys: [it.key] }) : undefined}
          catalog={catIndex}
        />
      </div>
    );
  };

  const sectionPanels = (list: SettingSection[]) =>
    list.map((s) => {
      const shown = s.settings.filter((it) => matchesQuery(it, s, query));
      if (!shown.length) return null;
      return (
        <Panel key={`${s.id}:${s.settings[0]?.target ?? ""}`} section={s}>
          {shown.map((it) => tile(s, it))}
        </Panel>
      );
    });

  const ofCategory = (id: string) =>
    sections.filter(
      (s) =>
        s.category === id || (id === "tool_service" && s.settings[0]?.target === "tool_service"),
    );

  const body = (): ReactNode => {
    if (query.trim()) {
      const panels = sectionPanels(sections).filter(Boolean);
      return panels.length ? (
        panels
      ) : (
        <EmptyState
          icon={<Search />}
          title="No setting matches"
          description="Try a key, a label or a file name."
        />
      );
    }
    switch (active) {
      case "overview": {
        const overridden = [...items.values()].filter((i) => i.overridden);
        return (
          <div className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <Kpi
                label={`${PROVIDER.models} models`}
                value={catalog.data?.model_count ?? "—"}
                hint={`${PROVIDER.modelCatalog}, fetched ${formatWhen(catalog.data?.fetched_at)}`}
              />
              <Kpi label="Changed from default" value={overridden.length} />
              <Kpi
                label="Waiting for a restart"
                value={[...items.values()].filter((i) => i.restart_pending).length}
              />
              <Kpi
                label="Tool Service"
                value={q.data?.tool_service.reachable ? "Up" : "Down"}
                hint={q.data?.tool_service.url}
              />
            </div>
            {overridden.length > 0 && (
              <SectionCard title="Changed from default">
                <ul className="divide-y divide-border text-sm">
                  {overridden.map((i) => (
                    <li key={draftKey(i.target, i.key)} className="flex items-center gap-2 py-1.5">
                      <span className="font-medium">{i.label}</span>
                      <span className="font-mono text-[11px] text-muted-foreground">{i.key}</span>
                      <button
                        type="button"
                        className="ml-auto text-xs text-primary hover:underline"
                        onClick={() =>
                          void navigate({
                            search: {
                              category: sections.find((s) => s.id === i.section)?.category,
                            },
                          })
                        }
                      >
                        Open
                      </button>
                    </li>
                  ))}
                </ul>
              </SectionCard>
            )}
          </div>
        );
      }
      case "models":
        return (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                disabled={!canEdit || refreshModels.isPending}
                onClick={() => refreshModels.mutate()}
              >
                {refreshModels.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}{" "}
                Refresh from {VERTEX}
              </Button>
              <Button
                variant="outline"
                disabled={!canEdit || review.isPending}
                onClick={() => review.mutate()}
              >
                {review.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />} Review
                model settings
              </Button>
            </div>
            {report && (
              <RefreshReportCard
                report={report}
                modelCount={catalog.data?.model_count ?? report.added.length}
              />
            )}
            <ModelUsageMap sections={ofCategory("models")} />
            {sectionPanels(ofCategory("models"))}
            <SectionCard
              title={PROVIDER.modelCatalog}
              description={`Live list from ${VERTEX} — fetched ${formatWhen(catalog.data?.fetched_at)}`}
            >
              {catalog.isLoading ? (
                <Skeleton className="h-40" />
              ) : (
                <ModelCatalogBrowser models={catalog.data?.models ?? []} />
              )}
              {catalog.data?.error && (
                <p className="mt-2 text-xs text-red-400">{catalog.data.error}</p>
              )}
            </SectionCard>
          </div>
        );
      case "process":
        return (
          <div className="space-y-4">
            {sectionPanels(ofCategory("process"))}
            <ProcessTemplatesPanel />
          </div>
        );
      case "safety":
        return <ToolSafetyPanel />;
      case "vault":
        return (
          <div className="space-y-4">
            {sectionPanels(ofCategory("vault"))}
            <VaultPanel />
          </div>
        );
      case "cleanup":
        return <CleanupPanel />;
      default:
        return sectionPanels(ofCategory(active));
    }
  };

  const cat = CATEGORIES.find((c) => c.id === active) ?? CATEGORIES[0]!;
  return (
    <div className="space-y-5 pb-20">
      <PageHeader
        eyebrow="System"
        title="Settings"
        description="Every value the backend and the Tool Service read, with where it is used and what changing it does."
        actions={
          canEdit && (
            <Button variant="outline" onClick={() => setConfirmAll(true)}>
              <RotateCcw /> Reset all
            </Button>
          )
        }
      />
      {q.isLoading ? (
        <Skeleton className="h-96" />
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : (
        <>
          <StatusStrip
            toolService={q.data!.tool_service}
            catalogFetched={q.data!.catalog.fetched_at}
            restart={q.data!.restart_pending}
          />
          <div className="grid gap-5 lg:grid-cols-[220px_1fr]">
            <nav className="space-y-0.5 self-start lg:sticky lg:top-4">
              <div className="relative mb-2">
                <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                <Input
                  ref={searchRef}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search  /"
                  className="h-8 pl-8"
                />
              </div>
              {CATEGORIES.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => {
                    setQuery("");
                    void navigate({ search: { category: c.id === "overview" ? undefined : c.id } });
                  }}
                  className={cn(
                    "flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-sm",
                    c.id === active && !query
                      ? "bg-muted font-medium text-foreground"
                      : "text-muted-foreground hover:bg-muted/50 hover:text-foreground",
                  )}
                >
                  <c.icon className="h-4 w-4" /> {c.label}
                </button>
              ))}
            </nav>
            <div className="min-w-0 space-y-4">
              {!query && (
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <h2 className="text-lg font-semibold">{cat.label}</h2>
                    <p className="text-sm text-muted-foreground">{cat.description}</p>
                  </div>
                  {canEdit &&
                    !["overview", "safety", "cleanup"].includes(active) &&
                    ofCategory(active).some((s) => s.settings.some((i) => i.overridden)) && (
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={reset.isPending}
                        onClick={() => {
                          for (const s of ofCategory(active))
                            reset.mutate({
                              target: s.settings[0]?.target ?? "backend",
                              section: s.id,
                            });
                        }}
                      >
                        <RotateCcw /> Reset this category
                      </Button>
                    )}
                </div>
              )}
              {body()}
            </div>
          </div>
        </>
      )}

      {changes.length > 0 && (
        <div className="fixed inset-x-0 bottom-4 z-40 mx-auto flex w-fit items-center gap-3 rounded-full border border-border bg-card px-4 py-2 shadow-lg">
          <span className="text-sm">
            {changes.length} unsaved change{changes.length === 1 ? "" : "s"}
          </span>
          <Button size="sm" variant="ghost" onClick={() => setDraft({})}>
            <Undo2 /> Discard
          </Button>
          <Button size="sm" disabled={!canEdit || save.isPending} onClick={() => save.mutate()}>
            {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save
          </Button>
        </div>
      )}

      <AlertDialog open={confirmAll} onOpenChange={setConfirmAll}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Reset every setting to default?</AlertDialogTitle>
            <AlertDialogDescription>
              Every override on the backend and the Tool Service is removed, and each setting goes
              back to its environment value or built-in default.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={(e) => {
                e.preventDefault();
                void Promise.all([
                  reset.mutateAsync({ target: "backend" }),
                  reset.mutateAsync({ target: "tool_service" }),
                ]).catch(() => undefined);
              }}
            >
              Reset every setting to default
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
