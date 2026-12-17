/**
 * Every model setting on both services, what it is set to, and every place in the code that reads
 * it, so it answers "where does changing this matter"; plus the model catalog browser and the
 * refresh report.
 */
import { useMemo, useState } from "react";
import { FileCode2, Search } from "lucide-react";

import type { CatalogModel, RefreshReport, SettingSection } from "@/api/settings";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

import { ModelFacts, ModelStatusChip } from "./SettingControls";
import { displayValue, formatWhen } from "./settingsModel";

export function ModelUsageMap({ sections }: { sections: SettingSection[] }) {
  const rows = sections.flatMap((s) =>
    s.settings
      .filter((i) => i.type === "model" || i.type === "model_list")
      .map((i) => ({ section: s, item: i })),
  );
  if (!rows.length) return <p className="text-sm text-muted-foreground">No model settings.</p>;
  return (
    <div className="overflow-x-auto rounded-lg border border-border">
      <table className="w-full text-sm">
        <thead className="bg-muted/40 text-xs text-muted-foreground">
          <tr>
            <th className="px-3 py-2 text-left">Setting</th>
            <th className="px-3 py-2 text-left">Model</th>
            <th className="px-3 py-2 text-left">Read by</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {rows.map(({ section, item }) => (
            <tr key={`${item.target}:${item.key}`} className="align-top">
              <td className="px-3 py-2">
                <p className="font-medium">{item.label}</p>
                <p className="text-[11px] text-muted-foreground">
                  {section.title} · {item.target === "tool_service" ? "Tool Service" : "Backend"}
                </p>
              </td>
              <td className="px-3 py-2">
                <p className="font-mono text-xs">{displayValue(item, item.value)}</p>
                {item.model_status?.map((s) => (
                  <ModelStatusChip key={s.model} status={s} />
                ))}
              </td>
              <td className="px-3 py-2">
                <ul className="space-y-0.5">
                  {item.used_in.map((f) => (
                    <li
                      key={f}
                      className="flex items-center gap-1 font-mono text-[11px] text-muted-foreground"
                    >
                      <FileCode2 className="h-3 w-3" /> {f}
                    </li>
                  ))}
                </ul>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const KIND_LABEL: Record<string, string> = {
  chat: "Text & chat",
  image: "Image generation",
  embedding: "Embeddings",
  other: "Other",
};

export function ModelCatalogBrowser({ models }: { models: CatalogModel[] }) {
  const [q, setQ] = useState("");
  const [cap, setCap] = useState<string | null>(null);
  const caps = useMemo(
    () =>
      [
        ...new Set(
          models.flatMap((m) =>
            Object.entries(m.capabilities)
              .filter(([, v]) => v)
              .map(([k]) => k),
          ),
        ),
      ].sort(),
    [models],
  );
  const shown = models
    .filter(
      (m) =>
        (!q ||
          `${m.id} ${m.name} ${m.description} ${m.best_for ?? ""} ${m.aliases.join(" ")}`
            .toLowerCase()
            .includes(q.toLowerCase())) &&
        (!cap || m.capabilities[cap]),
    )
    .sort((a, b) => (a.order ?? 999) - (b.order ?? 999) || a.id.localeCompare(b.id));
  return (
    <div className="space-y-3">
      <div className="relative">
        <Search className="absolute top-2.5 left-2.5 h-4 w-4 text-muted-foreground" />
        <Input
          className="pl-8"
          placeholder="Search models"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      <div className="flex flex-wrap gap-1">
        {caps.map((c) => (
          <button
            key={c}
            type="button"
            onClick={() => setCap(cap === c ? null : c)}
            className={cn(
              "rounded-full border px-2 py-0.5 text-[11px]",
              cap === c
                ? "border-primary bg-primary/15 text-primary"
                : "border-border text-muted-foreground",
            )}
          >
            {c.replace(/_/g, " ")}
          </button>
        ))}
      </div>
      <ul className="max-h-[480px] divide-y divide-border overflow-y-auto rounded-lg border border-border">
        {shown.map((m) => (
          <li key={m.id} className="space-y-0.5 px-3 py-2">
            <p className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium">{m.name || m.id}</span>
              <span className="font-mono text-[11px] text-muted-foreground">{m.id}</span>
              {m.kind && (
                <span className="rounded border border-border px-1.5 text-[10px] text-muted-foreground">
                  {KIND_LABEL[m.kind] ?? m.kind}
                </span>
              )}
              {m.tier && (
                <span className="rounded bg-primary/10 px-1.5 text-[10px] text-primary">
                  {m.tier} tier
                </span>
              )}
              {m.deprecation && (
                <span className="rounded bg-amber-500/15 px-1.5 text-[10px] text-amber-300">
                  deprecated
                  {m.deprecation_replacement_model ? ` → ${m.deprecation_replacement_model}` : ""}
                </span>
              )}
            </p>
            {m.description && <p className="text-xs text-muted-foreground">{m.description}</p>}
            {m.best_for && (
              <p className="text-xs">
                <span className="text-muted-foreground">Best for: </span>
                {m.best_for}
              </p>
            )}
            <ModelFacts model={m} />
          </li>
        ))}
        {!shown.length && (
          <li className="px-3 py-4 text-sm text-muted-foreground">No model matches.</li>
        )}
      </ul>
    </div>
  );
}

export function RefreshReportCard({
  report,
  modelCount,
}: {
  report: RefreshReport;
  modelCount: number;
}) {
  return (
    <div className="space-y-2 rounded-lg border border-border p-3 text-sm">
      <p className="font-medium">Read {modelCount} models from Vertex AI.</p>
      <p className="text-xs text-muted-foreground">{formatWhen(report.fetched_at)}</p>
      {report.added.length > 0 && (
        <p className="text-xs text-emerald-300">New: {report.added.join(", ")}</p>
      )}
      {report.removed.length > 0 && (
        <p className="text-xs text-amber-300">Gone: {report.removed.join(", ")}</p>
      )}
      {report.upgraded.map((u) => (
        <p key={`${u.target}:${u.key}`} className="text-xs">
          {u.key}: {u.from ? `${u.from} → ` : ""}
          {u.to}
        </p>
      ))}
      {report.issues.length ? (
        <ul className="space-y-1">
          {report.issues.map((i) => (
            <li key={`${i.target}:${i.key}:${i.model}`} className="flex items-center gap-2 text-xs">
              <span className="font-medium">{i.label}</span> <ModelStatusChip status={i} />
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-muted-foreground">
          Every model setting points at a current model.
        </p>
      )}
    </div>
  );
}
