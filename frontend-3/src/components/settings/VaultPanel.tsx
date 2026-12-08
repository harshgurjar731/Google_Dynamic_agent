/**
 * Settings → Vault: every credential, service URL and account setting the platform's code may use.
 * A value is written once and never shown again. Each row says what it is, whether code can use it
 * now, and when and by what it was last used. Replacing keeps the previous version for rollback,
 * and every change, use and refusal is audited.
 *
 * The vault admin token lives in sessionStorage for this tab only. A revealed value stays on
 * screen briefly, then is dropped from memory. Master-key operations are admin only. Entries
 * created by a build's prerequisites are marked "from a build".
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Eye,
  History,
  KeyRound,
  Loader2,
  Lock,
  LockOpen,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  ScrollText,
  Search,
  ShieldAlert,
  Trash2,
  Upload,
} from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import {
  vaultApi,
  vaultToken,
  type VaultAuditEntry,
  type VaultOverview,
  type VaultSecret,
} from "@/api/vault";
import { SectionCard } from "@/components/shared/SectionCard";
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
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { VaultSecretDialog, type VaultSecretPreset } from "@/components/vault/VaultSecretDialog";
import { cn } from "@/lib/utils";

import { formatWhen } from "./settingsModel";

const KEY = ["vault"];
const REVEAL_MS = 15_000;
const isUnauthorised = (e: unknown) =>
  (e as { response?: { status?: number } } | null)?.response?.status === 401;

function UnlockDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const qc = useQueryClient();
  const [token, setToken] = useState("");
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Unlock the vault</DialogTitle>
          <DialogDescription>
            Changes need the vault admin token. It is kept for this tab only.
          </DialogDescription>
        </DialogHeader>
        <Input
          type="password"
          autoComplete="off"
          value={token}
          onChange={(e) => setToken(e.target.value)}
          placeholder="Vault admin token"
        />
        <DialogFooter>
          <Button
            disabled={!token.trim()}
            onClick={() => {
              vaultToken.set(token.trim());
              setToken("");
              toast.success("Vault unlocked in this tab.");
              void qc.invalidateQueries({ queryKey: KEY });
              onOpenChange(false);
            }}
          >
            <LockOpen /> Unlock
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function StatusBadges({ s }: { s: VaultSecret }) {
  const badges: Array<[string, string]> = [];
  if (s.status === "disabled") badges.push(["Disabled", "bg-muted text-muted-foreground"]);
  else if (s.status === "expired") badges.push(["Expired", "bg-red-500/15 text-red-300"]);
  else if (!s.has_value) badges.push(["No value", "bg-amber-500/15 text-amber-300"]);
  else badges.push(["Usable", "bg-emerald-500/15 text-emerald-300"]);
  if (s.expiring_soon) badges.push(["Expires soon", "bg-amber-500/15 text-amber-300"]);
  if (s.rotation_due) badges.push(["Rotation due", "bg-amber-500/15 text-amber-300"]);
  if (s.old_key) badges.push(["Old key", "bg-amber-500/15 text-amber-300"]);
  if (s.origin === "build") badges.push(["From a build", "bg-sky-500/15 text-sky-300"]);
  return (
    <span className="flex flex-wrap gap-1">
      {badges.map(([l, t]) => (
        <span key={l} className={cn("rounded px-1.5 py-0.5 text-[10px]", t)}>
          {l}
        </span>
      ))}
    </span>
  );
}

const csv = (v: string) =>
  v
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);

function EditDialog({
  secret,
  onOpenChange,
  onUnauthorised,
}: {
  secret: VaultSecret | null;
  onOpenChange: (o: boolean) => void;
  onUnauthorised: () => void;
}) {
  const qc = useQueryClient();
  const [form, setForm] = useState({
    label: "",
    service: "",
    description: "",
    tags: "",
    consumers: "",
    expires: "",
    disabled: false,
  });
  const [seen, setSeen] = useState<string | null>(null);
  if (secret && seen !== secret.id) {
    setSeen(secret.id);
    setForm({
      label: secret.label,
      service: secret.service,
      description: secret.description,
      tags: secret.tags.join(", "),
      consumers: secret.allowed_consumers.join(", "),
      expires: secret.expires_at?.slice(0, 10) ?? "",
      disabled: secret.disabled,
    });
  }
  const save = useMutation({
    mutationFn: () =>
      vaultApi.update(secret!.id, {
        label: form.label,
        service: form.service,
        description: form.description,
        tags: csv(form.tags),
        allowed_consumers: csv(form.consumers),
        disabled: form.disabled,
        ...(form.expires ? { expires_at: form.expires } : { clear_expiry: true }),
      }),
    onSuccess: () => {
      toast.success("Saved.");
      void qc.invalidateQueries({ queryKey: KEY });
      onOpenChange(false);
      setSeen(null);
    },
    onError: (e) => (isUnauthorised(e) ? onUnauthorised() : toast.error(errorMessage(e))),
  });
  return (
    <Dialog open={!!secret} onOpenChange={(o) => (onOpenChange(o), !o && setSeen(null))}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>Edit {secret?.name}</DialogTitle>
          <DialogDescription>
            Describes the entry and who may use it. The value is changed with “Replace value”.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label>Label</Label>
            <Input
              value={form.label}
              onChange={(e) => setForm({ ...form, label: e.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label>Service</Label>
            <Input
              value={form.service}
              onChange={(e) => setForm({ ...form, service: e.target.value })}
            />
          </div>
          <div className="space-y-1 sm:col-span-2">
            <Label>Description</Label>
            <Textarea
              rows={2}
              value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label>Tags</Label>
            <Input
              value={form.tags}
              onChange={(e) => setForm({ ...form, tags: e.target.value })}
              placeholder="comma, separated"
            />
          </div>
          <div className="space-y-1">
            <Label>Only these may use it</Label>
            <Input
              value={form.consumers}
              onChange={(e) => setForm({ ...form, consumers: e.target.value })}
              placeholder="empty: any code"
            />
          </div>
          <div className="space-y-1">
            <Label>Expires</Label>
            <Input
              type="date"
              value={form.expires}
              onChange={(e) => setForm({ ...form, expires: e.target.value })}
            />
          </div>
          <label className="flex items-center gap-2 self-end text-sm">
            <Switch
              checked={form.disabled}
              onCheckedChange={(c) => setForm({ ...form, disabled: c })}
            />{" "}
            Disabled
          </label>
        </div>
        <DialogFooter>
          <Button disabled={save.isPending} onClick={() => save.mutate()}>
            {save.isPending && <Loader2 className="animate-spin" />} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function HistoryDialog({
  secret,
  onOpenChange,
  onUnauthorised,
}: {
  secret: VaultSecret | null;
  onOpenChange: (o: boolean) => void;
  onUnauthorised: () => void;
}) {
  const qc = useQueryClient();
  const versions = useQuery({
    queryKey: ["vault", "versions", secret?.id],
    queryFn: () => vaultApi.versions(secret!.id),
    enabled: !!secret,
  });
  const audit = useQuery({
    queryKey: ["vault", "audit", secret?.id],
    queryFn: () => vaultApi.audit({ secret_id: secret!.id, limit: 50 }),
    enabled: !!secret,
  });
  const rollback = useMutation({
    mutationFn: (v: number) => vaultApi.rollback(secret!.id, v),
    onSuccess: (_r, v) => {
      toast.success(`Restored version ${v} as a new version.`);
      void qc.invalidateQueries({ queryKey: KEY });
    },
    onError: (e) => (isUnauthorised(e) ? onUnauthorised() : toast.error(errorMessage(e))),
  });
  return (
    <Dialog open={!!secret} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>History of {secret?.name}</DialogTitle>
          <DialogDescription>
            Every version is kept encrypted; restoring one makes it the newest version, so a
            rollback can itself be undone.
          </DialogDescription>
        </DialogHeader>
        <ul className="divide-y divide-border rounded-md border border-border text-sm">
          {(versions.data ?? []).map((v) => (
            <li key={v.version} className="flex items-center gap-3 px-3 py-1.5">
              <span className="w-10 text-xs text-muted-foreground">v{v.version}</span>
              <span className="font-mono text-xs">{v.hint ?? "—"}</span>
              <span className="text-xs text-muted-foreground">{formatWhen(v.created_at)}</span>
              {v.current ? (
                <span className="ml-auto text-xs text-emerald-300">current</span>
              ) : (
                <Button
                  size="sm"
                  variant="ghost"
                  className="ml-auto h-7"
                  disabled={rollback.isPending}
                  onClick={() => rollback.mutate(v.version)}
                >
                  <RotateCcw /> Restore
                </Button>
              )}
            </li>
          ))}
        </ul>
        <AuditRows rows={audit.data ?? []} />
      </DialogContent>
    </Dialog>
  );
}

function AuditRows({ rows }: { rows: VaultAuditEntry[] }) {
  if (!rows.length) return <p className="text-sm text-muted-foreground">Nothing audited yet.</p>;
  return (
    <ul className="max-h-72 divide-y divide-border overflow-y-auto rounded-md border border-border text-xs">
      {rows.map((r) => (
        <li key={r.id} className="flex flex-wrap gap-x-3 gap-y-0.5 px-3 py-1.5">
          <span className="w-36 text-muted-foreground">{formatWhen(r.at)}</span>
          <span className={cn("font-medium", r.outcome && r.outcome !== "ok" && "text-red-400")}>
            {r.action}
          </span>
          {r.secret_name && <span className="font-mono">{r.secret_name}</span>}
          {r.consumer && <span className="text-muted-foreground">by {r.consumer}</span>}
          {r.actor && <span className="text-muted-foreground">({r.actor})</span>}
          {r.detail && <span className="w-full text-muted-foreground">{r.detail}</span>}
        </li>
      ))}
    </ul>
  );
}

function AuditLog() {
  const [action, setAction] = useState("");
  const audit = useQuery({
    queryKey: ["vault", "audit", "all", action],
    queryFn: () => vaultApi.audit({ limit: 200, ...(action ? { action } : {}) }),
  });
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-1">
        {[
          "",
          "create",
          "set_value",
          "update",
          "use",
          "denied",
          "reveal",
          "rollback",
          "delete",
          "rotate_key",
        ].map((a) => (
          <button
            key={a || "all"}
            type="button"
            onClick={() => setAction(a)}
            className={cn(
              "rounded-full border px-2 py-0.5 text-[11px]",
              action === a
                ? "border-primary bg-primary/15 text-primary"
                : "border-border text-muted-foreground",
            )}
          >
            {a || "everything"}
          </button>
        ))}
      </div>
      {audit.isLoading ? (
        <Loader2 className="h-4 w-4 animate-spin" />
      ) : (
        <AuditRows rows={audit.data ?? []} />
      )}
    </div>
  );
}

function KeyCard({
  overview,
  onUnauthorised,
}: {
  overview: VaultOverview;
  onUnauthorised: () => void;
}) {
  const qc = useQueryClient();
  const rotate = useMutation({
    mutationFn: vaultApi.rotateKey,
    onSuccess: (r) => {
      toast.success(
        `${r.rotated} value(s) re-encrypted with key ${r.primary_key_id}${r.failed ? `; ${r.failed} failed` : ""}.`,
      );
      void qc.invalidateQueries({ queryKey: KEY });
    },
    onError: (e) => (isUnauthorised(e) ? onUnauthorised() : toast.error(errorMessage(e))),
  });
  const generate = useMutation({
    mutationFn: vaultApi.generateKey,
    onSuccess: (r) => {
      void navigator.clipboard.writeText(r.key).then(
        () => toast.success("Key copied.", { description: r.instructions }),
        () => toast.error("Could not copy the key."),
      );
    },
    onError: (e) => (isUnauthorised(e) ? onUnauthorised() : toast.error(errorMessage(e))),
  });
  const k = overview.key;
  return (
    <div className="space-y-2 text-sm">
      <p>
        Master key from <span className="font-medium">{k.source}</span>
        {k.primary_key_id ? <span className="font-mono text-xs"> · {k.primary_key_id}</span> : null}
        {(k.key_ids?.length ?? 0) > 1 ? (
          <span className="text-xs text-muted-foreground">
            {" "}
            · {k.key_ids!.length - 1} older key(s) still readable
          </span>
        ) : null}
      </p>
      {!!k.on_old_key && (
        <p className="text-xs text-amber-300">
          {k.on_old_key} value(s) are still encrypted with an older key.
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          variant="outline"
          disabled={rotate.isPending}
          onClick={() =>
            window.confirm("Re-encrypt every value with the current primary key?") &&
            rotate.mutate()
          }
        >
          {rotate.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Re-encrypt with
          the current key
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={generate.isPending}
          onClick={() => generate.mutate()}
        >
          <KeyRound /> Generate a new key
        </Button>
      </div>
    </div>
  );
}

export function VaultPanel() {
  const qc = useQueryClient();
  const overview = useQuery({ queryKey: KEY, queryFn: vaultApi.overview });
  const [query, setQuery] = useState("");
  const [unlock, setUnlock] = useState(false);
  const [adding, setAdding] = useState<VaultSecretPreset | null>(null);
  const [editing, setEditing] = useState<VaultSecret | null>(null);
  const [history, setHistory] = useState<VaultSecret | null>(null);
  const [revealed, setRevealed] = useState<{ id: string; value: string } | null>(null);
  const [unlocked, setUnlocked] = useState(() => !!vaultToken.get());

  useEffect(() => {
    if (!revealed) return;
    const t = window.setTimeout(() => setRevealed(null), REVEAL_MS);
    return () => window.clearTimeout(t);
  }, [revealed]);

  const askUnlock = () => {
    toast.error("The vault admin token is needed for that.");
    setUnlock(true);
  };
  const remove = useMutation({
    mutationFn: (s: VaultSecret) => vaultApi.remove(s.id),
    onSuccess: () => {
      toast.success("Deleted.");
      void qc.invalidateQueries({ queryKey: KEY });
    },
    onError: (e) => (isUnauthorised(e) ? askUnlock() : toast.error(errorMessage(e))),
  });
  const reveal = useMutation({
    mutationFn: (s: VaultSecret) =>
      vaultApi.reveal(s.id).then((r) => ({ id: s.id, value: r.value })),
    onSuccess: setRevealed,
    onError: (e) => (isUnauthorised(e) ? askUnlock() : toast.error(errorMessage(e))),
  });

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (overview.data?.secrets ?? []).filter(
      (s) =>
        !q ||
        `${s.name} ${s.label} ${s.service} ${s.kind_label} ${s.tags.join(" ")}`
          .toLowerCase()
          .includes(q),
    );
  }, [overview.data, query]);

  if (overview.isLoading) return <Loader2 className="h-4 w-4 animate-spin" />;
  if (!overview.data) return <p className="text-sm text-red-400">{errorMessage(overview.error)}</p>;
  const o = overview.data;
  const services = [...new Set(rows.map((r) => r.service || "General"))];

  return (
    <div className="space-y-4">
      {!o.enabled && (
        <p className="flex items-center gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 p-2 text-sm text-amber-300">
          <ShieldAlert className="h-4 w-4" /> The vault is switched off: code reads credentials from
          the environment only.
        </p>
      )}
      <SectionCard
        icon={Lock}
        title="Vault"
        description={`${o.summary.total} entries · ${o.summary.active} usable${o.summary.attention ? ` · ${o.summary.attention} need attention` : ""}${o.env_fallback ? " · falls back to the environment" : ""}`}
        actions={
          <>
            {o.admin_token_required &&
              (unlocked ? (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    vaultToken.set("");
                    setUnlocked(false);
                    toast.success("Vault locked in this tab.");
                  }}
                >
                  <Lock /> Lock
                </Button>
              ) : (
                <Button size="sm" variant="outline" onClick={() => setUnlock(true)}>
                  <LockOpen /> Unlock
                </Button>
              ))}
            <Button size="sm" onClick={() => setAdding({})}>
              <Plus /> Add
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <div className="relative">
            <Search className="absolute top-2.5 left-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              className="pl-8"
              placeholder="Search by name, service, kind or tag"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          {services.map((svc) => (
            <div key={svc}>
              <p className="mb-1 text-[11px] font-semibold text-muted-foreground uppercase">
                {svc}
              </p>
              <ul className="divide-y divide-border rounded-md border border-border">
                {rows
                  .filter((r) => (r.service || "General") === svc)
                  .map((s) => (
                    <li
                      key={s.id}
                      className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-sm"
                    >
                      <div className="min-w-0 flex-1">
                        <p className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs font-semibold">{s.name}</span>
                          {s.label !== s.name && (
                            <span className="text-muted-foreground">{s.label}</span>
                          )}
                          <span className="text-[11px] text-muted-foreground">{s.kind_label}</span>
                          <StatusBadges s={s} />
                        </p>
                        <p className="text-[11px] text-muted-foreground">
                          {revealed?.id === s.id ? (
                            <span className="font-mono text-foreground">{revealed.value}</span>
                          ) : (
                            <span className="font-mono">{s.hint ?? "—"}</span>
                          )}{" "}
                          · v{s.version} ·{" "}
                          {s.last_used_at
                            ? `used ${s.use_count}× · last ${formatWhen(s.last_used_at)}${s.last_used_by ? ` by ${s.last_used_by}` : ""}`
                            : "never used"}
                          {s.allowed_consumers.length
                            ? ` · only ${s.allowed_consumers.join(", ")}`
                            : ""}
                        </p>
                      </div>
                      <div className="flex gap-0.5">
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-7 w-7"
                          title="Replace value"
                          onClick={() => setAdding({ replace: { id: s.id, name: s.name } })}
                        >
                          <Upload />
                        </Button>
                        {o.allow_reveal && (
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-7 w-7"
                            title="Reveal briefly"
                            disabled={reveal.isPending}
                            onClick={() => reveal.mutate(s)}
                          >
                            <Eye />
                          </Button>
                        )}
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-7 w-7"
                          title="Edit"
                          onClick={() => setEditing(s)}
                        >
                          <Pencil />
                        </Button>
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-7 w-7"
                          title="History"
                          onClick={() => setHistory(s)}
                        >
                          <History />
                        </Button>
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-7 w-7"
                          title="Delete"
                          onClick={() =>
                            window.confirm(`Delete ${s.name}? Code that uses it stops working.`) &&
                            remove.mutate(s)
                          }
                        >
                          <Trash2 />
                        </Button>
                      </div>
                    </li>
                  ))}
              </ul>
            </div>
          ))}
          {!rows.length && (
            <p className="text-sm text-muted-foreground">
              {query ? "Nothing matches." : "The vault is empty."}
            </p>
          )}
        </div>
      </SectionCard>
      <SectionCard icon={KeyRound} title="Master key" description="Admin only.">
        <KeyCard overview={o} onUnauthorised={askUnlock} />
      </SectionCard>
      <SectionCard icon={ScrollText} title="Audit log" description="Every change, use and refusal.">
        <AuditLog />
      </SectionCard>
      <UnlockDialog
        open={unlock}
        onOpenChange={(v) => {
          setUnlock(v);
          if (!v) setUnlocked(!!vaultToken.get());
        }}
      />
      <VaultSecretDialog
        open={adding !== null}
        onOpenChange={(v) => !v && setAdding(null)}
        preset={adding ?? undefined}
        onSaved={() => void qc.invalidateQueries({ queryKey: KEY })}
      />
      <EditDialog
        secret={editing}
        onOpenChange={(v) => !v && setEditing(null)}
        onUnauthorised={askUnlock}
      />
      <HistoryDialog
        secret={history}
        onOpenChange={(v) => !v && setHistory(null)}
        onUnauthorised={askUnlock}
      />
    </div>
  );
}
