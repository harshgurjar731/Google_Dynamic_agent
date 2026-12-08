/**
 * Settings → Tool safety: one grid, a row per rule and a column per place a rule can apply. Each
 * row has an on/off switch and a strictness; each cell says whether the rule applies there.
 * Everything ships off. Toggles are optimistic. Columns are grouped by what applying means: guiding
 * the AI while it designs, or screening a request before code is built.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Pencil, Plus, PowerOff, ShieldCheck, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { safetyApi, type SafetyPayload, type SafetyRule, type SafetyRuleInput } from "@/api/safety";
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
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

const KEY = ["safety-rules"];

export function StrictnessPicker({
  value,
  options,
  onChange,
  disabled,
}: {
  value: string;
  options: SafetyPayload["strictness"];
  onChange: (v: string) => void;
  disabled?: boolean | undefined;
}) {
  return (
    <div className="inline-flex rounded-md border border-border p-0.5">
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          disabled={disabled}
          title={`Guidance: ${o.guidance}\nScreen: ${o.screen}`}
          onClick={() => onChange(o.id)}
          className={cn(
            "rounded px-2 py-0.5 text-[11px]",
            value === o.id
              ? "bg-primary text-primary-foreground"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function RuleDialog({
  open,
  onOpenChange,
  rule,
  payload,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  rule: SafetyRule | null;
  payload: SafetyPayload;
}) {
  const qc = useQueryClient();
  const [form, setForm] = useState<SafetyRuleInput>({
    title: "",
    rule: "",
    strictness: "standard",
    applies_to: [],
    enabled: false,
  });
  const [seen, setSeen] = useState<string | null>(null);
  const id = rule?.id ?? "new";
  if (open && seen !== id) {
    setSeen(id);
    setForm(
      rule
        ? {
            title: rule.title,
            rule: rule.rule,
            strictness: rule.strictness,
            applies_to: rule.applies_to,
            enabled: rule.enabled,
          }
        : { title: "", rule: "", strictness: "standard", applies_to: [], enabled: false },
    );
  }
  const save = useMutation({
    mutationFn: () => (rule ? safetyApi.update(rule.id, form) : safetyApi.create(form)),
    onSuccess: () => {
      toast.success(rule ? "Rule saved." : "Rule added.");
      void qc.invalidateQueries({ queryKey: KEY });
      onOpenChange(false);
      setSeen(null);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const points = form.applies_to ?? [];
  return (
    <Dialog open={open} onOpenChange={(o) => (onOpenChange(o), !o && setSeen(null))}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>{rule ? "Edit rule" : "New safety rule"}</DialogTitle>
          <DialogDescription>
            Describe what a tool must not do, as the end of “A tool must not …”.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1">
            <Label>Title</Label>
            <Input
              value={form.title}
              onChange={(e) => setForm({ ...form, title: e.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label>A tool must not…</Label>
            <Textarea
              rows={3}
              value={form.rule}
              onChange={(e) => setForm({ ...form, rule: e.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label>Strictness</Label>
            <StrictnessPicker
              value={form.strictness ?? "standard"}
              options={payload.strictness}
              onChange={(v) => setForm({ ...form, strictness: v })}
            />
          </div>
          <div className="space-y-1">
            <Label>Applies</Label>
            {payload.points.map((p) => (
              <label key={p.id} className="flex items-start gap-2 text-sm">
                <Checkbox
                  className="mt-0.5"
                  checked={points.includes(p.id)}
                  onCheckedChange={(c) =>
                    setForm({
                      ...form,
                      applies_to: c === true ? [...points, p.id] : points.filter((x) => x !== p.id),
                    })
                  }
                />
                <span>
                  {p.label} <span className="block text-xs text-muted-foreground">{p.detail}</span>
                </span>
              </label>
            ))}
          </div>
          <label className="flex items-center gap-2 text-sm">
            <Switch
              checked={!!form.enabled}
              onCheckedChange={(c) => setForm({ ...form, enabled: c })}
            />{" "}
            On
          </label>
        </div>
        <DialogFooter>
          <Button
            disabled={
              form.title.trim().length < 3 || form.rule.trim().length < 10 || save.isPending
            }
            onClick={() => save.mutate()}
          >
            {save.isPending && <Loader2 className="animate-spin" />} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function ToolSafetyPanel() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: KEY, queryFn: safetyApi.list });
  const [editing, setEditing] = useState<SafetyRule | null | "new">(null);

  const patch = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Partial<SafetyRuleInput> }) =>
      safetyApi.update(id, body),
    onMutate: async ({ id, body }) => {
      await qc.cancelQueries({ queryKey: KEY });
      const prev = qc.getQueryData<SafetyPayload>(KEY);
      if (prev)
        qc.setQueryData<SafetyPayload>(KEY, {
          ...prev,
          rules: prev.rules.map((r) => (r.id === id ? ({ ...r, ...body } as SafetyRule) : r)),
        });
      return { prev };
    },
    onError: (e, _v, ctx) => {
      if (ctx?.prev) qc.setQueryData(KEY, ctx.prev);
      toast.error(errorMessage(e));
    },
    onSettled: () => void qc.invalidateQueries({ queryKey: KEY }),
  });
  const remove = useMutation({
    mutationFn: (id: string) => safetyApi.remove(id),
    onSuccess: () => {
      toast.success("Rule deleted.");
      void qc.invalidateQueries({ queryKey: KEY });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const allOff = useMutation({
    mutationFn: safetyApi.turnAllOff,
    onSuccess: (r) => {
      qc.setQueryData(KEY, r);
      toast.success(`${r.turned_off} rule(s) switched off. No rule applies anywhere now.`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (q.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  if (!q.data) return <p className="text-sm text-red-400">{errorMessage(q.error)}</p>;
  const { rules, points, strictness, summary } = q.data;
  const guidance = points.filter((p) => p.kind === "guidance");
  const screens = points.filter((p) => p.kind === "screen");
  const cols = [...guidance, ...screens];

  return (
    <SectionCard
      icon={ShieldCheck}
      title="Tool safety"
      description={
        summary.active_rules
          ? `${summary.active_rules} rule(s) on, applying at ${summary.points_in_use} place(s).`
          : "Everything is off: no rule applies anywhere."
      }
      actions={
        <>
          <Button
            size="sm"
            variant="outline"
            disabled={!summary.active_rules || allOff.isPending}
            onClick={() => allOff.mutate()}
          >
            <PowerOff /> Turn all off
          </Button>
          <Button size="sm" onClick={() => setEditing("new")}>
            <Plus /> New rule
          </Button>
        </>
      }
    >
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-[11px] text-muted-foreground">
              <th />
              <th />
              <th />
              <th
                colSpan={guidance.length}
                className="border-b border-border px-1 pb-1 text-center"
              >
                Guiding the AI while it designs
              </th>
              <th colSpan={screens.length} className="border-b border-border px-1 pb-1 text-center">
                Screening before code is built
              </th>
              <th />
            </tr>
            <tr className="text-[11px] text-muted-foreground">
              <th className="px-2 py-1 text-left">On</th>
              <th className="px-2 py-1 text-left">Rule</th>
              <th className="px-2 py-1 text-left">Strictness</th>
              {cols.map((p) => (
                <th
                  key={p.id}
                  className="max-w-24 px-1 py-1 text-center font-normal"
                  title={p.detail}
                >
                  {p.label}
                </th>
              ))}
              <th />
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rules.map((r) => (
              <tr key={r.id} className={cn(!r.enabled && "opacity-60")}>
                <td className="px-2 py-2">
                  <Switch
                    checked={r.enabled}
                    onCheckedChange={(c) => patch.mutate({ id: r.id, body: { enabled: c } })}
                  />
                </td>
                <td className="max-w-md px-2 py-2">
                  <p className="font-medium">{r.title}</p>
                  <p className="text-xs text-muted-foreground">A tool must not {r.rule}</p>
                </td>
                <td className="px-2 py-2">
                  <StrictnessPicker
                    value={r.strictness}
                    options={strictness}
                    onChange={(v) => patch.mutate({ id: r.id, body: { strictness: v } })}
                  />
                </td>
                {cols.map((p) => {
                  const on = r.applies_to.includes(p.id);
                  return (
                    <td key={p.id} className="px-1 py-2 text-center">
                      <Checkbox
                        checked={on}
                        onCheckedChange={(c) =>
                          patch.mutate({
                            id: r.id,
                            body: {
                              applies_to:
                                c === true
                                  ? [...r.applies_to, p.id]
                                  : r.applies_to.filter((x) => x !== p.id),
                            },
                          })
                        }
                        aria-label={`${r.title} at ${p.label}`}
                      />
                    </td>
                  );
                })}
                <td className="px-2 py-2 whitespace-nowrap">
                  <Button
                    size="icon"
                    variant="ghost"
                    className="h-7 w-7"
                    aria-label="Edit"
                    onClick={() => setEditing(r)}
                  >
                    <Pencil />
                  </Button>
                  {!r.builtin && (
                    <Button
                      size="icon"
                      variant="ghost"
                      className="h-7 w-7"
                      aria-label="Delete"
                      onClick={() => window.confirm(`Delete “${r.title}”?`) && remove.mutate(r.id)}
                    >
                      <Trash2 />
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <RuleDialog
        open={editing !== null}
        onOpenChange={(o) => !o && setEditing(null)}
        rule={editing === "new" ? null : editing}
        payload={q.data}
      />
    </SectionCard>
  );
}
