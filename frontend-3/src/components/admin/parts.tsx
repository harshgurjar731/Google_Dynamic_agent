/**
 * Shared admin-console UI: page layout, badges, confirm dialog, invite/reset link dialog,
 * the membership editor and audit-action wording. Links are copied for the admin to send;
 * the platform sends no email.
 */
import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, Copy, Plus, Trash2, type LucideIcon } from "lucide-react";
import { toast } from "sonner";

import {
  adminApi,
  type AdminLink,
  type AdminRole,
  type AdminWorkspace,
  type KeyStatus,
} from "@/api/auth";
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
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { StatusPill } from "@/components/ui/StatusPill";
import type { StatusIdentity } from "@/lib/status";
import { formatTimestamp } from "@/lib/status";
import { cn } from "@/lib/utils";

// ── layout ───────────────────────────────────────────────────────────────

export function AdminPage({
  children,
  className,
}: {
  children: ReactNode;
  className?: string | undefined;
}) {
  return (
    <div className={cn("mx-auto w-full max-w-6xl space-y-6 p-4 sm:p-6", className)}>{children}</div>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <h1 className="font-display text-2xl font-bold tracking-tight [overflow-wrap:anywhere]">
          {title}
        </h1>
        {description && (
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{description}</p>
        )}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function StatCard({
  label,
  value,
  icon: Icon,
  hint,
  tone,
}: {
  label: string;
  value: ReactNode;
  icon?: LucideIcon;
  hint?: ReactNode;
  tone?: "warn" | "bad" | undefined;
}) {
  return (
    <div
      className={cn(
        "rounded-xl border border-border bg-card p-4",
        tone === "warn" && "border-amber-500/40",
        tone === "bad" && "border-red-500/40",
      )}
    >
      <div className="flex items-center justify-between">
        <p className="eyebrow">{label}</p>
        {Icon && <Icon className="h-4 w-4 text-muted-foreground" />}
      </div>
      <p className="mt-2 font-display text-2xl font-bold tabular-nums">{value}</p>
      {hint && <p className="mt-1 text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

export function Panel({
  title,
  description,
  actions,
  children,
  className,
}: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string | undefined;
}) {
  return (
    <section className={cn("rounded-xl border border-border bg-card", className)}>
      {(title || actions) && (
        <div className="flex items-start justify-between gap-3 border-b border-border px-4 py-3">
          <div>
            {title && <h2 className="text-sm font-semibold">{title}</h2>}
            {description && <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>}
          </div>
          {actions}
        </div>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

// ── badges ───────────────────────────────────────────────────────────────

const GOOD = "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
const WARN = "bg-amber-500/15 text-amber-300 border-amber-500/30";
const BAD = "bg-red-500/15 text-red-300 border-red-500/30";
const IDLE = "bg-slate-500/15 text-slate-300 border-slate-500/30";

const id = (label: string, className: string, dot: string, pulse = false): StatusIdentity => ({
  label,
  className,
  dot,
  pulse,
});

export function UserStatusBadge({
  status,
  locked,
  mustChange,
}: {
  status: string;
  locked?: boolean | undefined;
  mustChange?: boolean | undefined;
}) {
  if (locked) return <StatusPill identity={id("Locked", BAD, "bg-red-400")} />;
  if (status === "disabled") return <StatusPill identity={id("Disabled", IDLE, "bg-slate-400")} />;
  if (status === "invited" || status === "pending")
    return <StatusPill identity={id("Invited", WARN, "bg-amber-400")} />;
  if (mustChange) return <StatusPill identity={id("Must set password", WARN, "bg-amber-400")} />;
  return <StatusPill identity={id("Active", GOOD, "bg-emerald-400")} />;
}

const KEY_STATUS: Record<string, StatusIdentity> = {
  valid: id("Verified", GOOD, "bg-emerald-400"),
  ok: id("Verified", GOOD, "bg-emerald-400"),
  invalid: id("Rejected", BAD, "bg-red-400"),
  unchecked: id("Not checked", IDLE, "bg-slate-400"),
  unreachable: id("Unreachable", WARN, "bg-amber-400"),
  rate_limited: id("Rate limited", WARN, "bg-amber-400"),
  error: id("Error", BAD, "bg-red-400"),
  unverified: id("Unverified", IDLE, "bg-slate-400"),
  none: id("No key", IDLE, "bg-slate-400"),
};

export function KeyStatusBadge({
  status,
  title,
}: {
  status: KeyStatus | null | undefined;
  title?: string | undefined;
}) {
  const identity = KEY_STATUS[String(status ?? "none")] ?? id(String(status), IDLE, "bg-slate-400");
  return (
    <span title={title}>
      <StatusPill identity={identity} />
    </span>
  );
}

const WORKER: Record<string, StatusIdentity> = {
  running: id("Worker running", GOOD, "bg-emerald-400", true),
  ok: id("Worker running", GOOD, "bg-emerald-400", true),
  starting: id("Worker starting", WARN, "bg-amber-400", true),
  stopped: id("Worker stopped", IDLE, "bg-slate-400"),
  idle: id("Worker idle", IDLE, "bg-slate-400"),
  crashed: id("Worker crashed", BAD, "bg-red-400"),
  unknown: id("Worker unknown", WARN, "bg-amber-400"),
  failed: id("Worker failed", BAD, "bg-red-400"),
  down: id("Worker down", BAD, "bg-red-400"),
  disabled: id("Workers off", IDLE, "bg-slate-400"),
};

export function WorkerBadge({ state }: { state: string | null | undefined }) {
  const key = String(state ?? "stopped").toLowerCase();
  return (
    <StatusPill identity={WORKER[key] ?? id(`Worker ${key}`, IDLE, "bg-slate-400")} size="xs" />
  );
}

export function OutcomeDot({ outcome }: { outcome: string | null | undefined }) {
  const o = String(outcome ?? "ok").toLowerCase();
  const cls =
    o === "ok" || o === "success"
      ? "bg-emerald-400"
      : o === "denied"
        ? "bg-amber-400"
        : "bg-red-400";
  return <span className={cn("inline-block h-2 w-2 shrink-0 rounded-full", cls)} title={o} />;
}

export function Chip({
  children,
  className,
}: {
  children: ReactNode;
  className?: string | undefined;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border border-border bg-muted/40 px-2 py-0.5 text-[11px] text-muted-foreground",
        className,
      )}
    >
      {children}
    </span>
  );
}

// ── confirm ──────────────────────────────────────────────────────────────

export function Confirm({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel = "Confirm",
  destructive = false,
  pending = false,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: ReactNode;
  confirmLabel?: string;
  destructive?: boolean;
  pending?: boolean;
  onConfirm: () => void;
}) {
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          {description && (
            <AlertDialogDescription asChild>
              <div>{description}</div>
            </AlertDialogDescription>
          )}
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={pending}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={pending}
            onClick={(e) => {
              e.preventDefault();
              onConfirm();
            }}
            className={cn(
              destructive && "bg-destructive text-destructive-foreground hover:bg-destructive/90",
            )}
          >
            {confirmLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

// ── links ────────────────────────────────────────────────────────────────

export function linkUrl(link: AdminLink | null | undefined): string {
  if (!link) return "";
  const path = link.link ?? link.url;
  if (path) {
    if (/^https?:\/\//.test(path)) return path;
    return typeof window !== "undefined" ? `${window.location.origin}${path}` : path;
  }
  if (!link.token) return "";
  const fromToken =
    link.kind === "reset" ? `/reset-password/${link.token}` : `/invite/${link.token}`;
  return typeof window !== "undefined" ? `${window.location.origin}${fromToken}` : fromToken;
}

export function LinkDialog({
  link,
  title,
  description,
  onClose,
}: {
  link: AdminLink | null;
  title?: string;
  description?: ReactNode;
  onClose: () => void;
}) {
  const url = linkUrl(link);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      toast.success("Link copied");
    } catch {
      toast.error("Couldn't copy automatically — select the link and copy it.");
    }
  };
  return (
    <Dialog open={!!link} onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>
            {title ?? (link?.kind === "reset" ? "Password reset link" : "Invite link")}
          </DialogTitle>
          <DialogDescription>
            {description ??
              "Send this link to the person yourself — the platform does not email it."}
            {link?.expires_at ? ` It expires ${formatTimestamp(link.expires_at)}.` : ""}
          </DialogDescription>
        </DialogHeader>
        <div className="flex gap-2">
          <Input
            readOnly
            value={url}
            onFocus={(e) => e.currentTarget.select()}
            className="font-mono text-xs"
          />
          <Button variant="outline" onClick={() => void copy()} aria-label="Copy link">
            {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
          </Button>
        </div>
        <DialogFooter>
          <Button onClick={onClose}>Done</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// ── memberships ──────────────────────────────────────────────────────────

export function useWorkspacesAndRoles(): {
  workspaces: AdminWorkspace[];
  roles: AdminRole[];
  isLoading: boolean;
} {
  const ws = useQuery({ queryKey: ["admin", "workspaces"], queryFn: adminApi.workspaces });
  const roles = useQuery({ queryKey: ["admin", "roles"], queryFn: adminApi.roles });
  return {
    workspaces: ws.data ?? [],
    roles: roles.data ?? [],
    isLoading: ws.isLoading || roles.isLoading,
  };
}

export interface MembershipRow {
  workspace_id: string;
  role_id: string;
}

export function MembershipEditor({
  value,
  onChange,
  disabled = false,
}: {
  value: MembershipRow[];
  onChange: (rows: MembershipRow[]) => void;
  disabled?: boolean;
}) {
  const { workspaces, roles } = useWorkspacesAndRoles();
  const used = new Set(value.map((r) => r.workspace_id));
  const free = workspaces.filter((w) => !used.has(w.id));
  const defaultRole = roles.find((r) => r.system_key === "viewer") ?? roles[0];
  const set = (i: number, patch: Partial<MembershipRow>) =>
    onChange(value.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="space-y-2">
      {value.map((row, i) => (
        <div key={`${row.workspace_id}:${i}`} className="flex items-center gap-2">
          <Select
            value={row.workspace_id}
            onValueChange={(v) => set(i, { workspace_id: v })}
            disabled={disabled}
          >
            <SelectTrigger className="h-8 flex-1 text-sm">
              <SelectValue placeholder="Workspace" />
            </SelectTrigger>
            <SelectContent>
              {workspaces
                .filter((w) => w.id === row.workspace_id || !used.has(w.id))
                .map((w) => (
                  <SelectItem key={w.id} value={w.id}>
                    {w.name}
                    {w.disabled ? " (disabled)" : ""}
                  </SelectItem>
                ))}
            </SelectContent>
          </Select>
          <Select
            value={row.role_id}
            onValueChange={(v) => set(i, { role_id: v })}
            disabled={disabled}
          >
            <SelectTrigger className="h-8 w-44 text-sm">
              <SelectValue placeholder="Role" />
            </SelectTrigger>
            <SelectContent>
              {roles.map((r) => (
                <SelectItem key={r.id} value={r.id}>
                  {r.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => onChange(value.filter((_, j) => j !== i))}
            disabled={disabled}
            aria-label="Remove membership"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </Button>
        </div>
      ))}
      {!value.length && (
        <p className="text-xs text-muted-foreground">
          No workspaces yet — the person can't sign in to any.
        </p>
      )}
      <Button
        variant="outline"
        size="sm"
        disabled={disabled || !free.length || !defaultRole}
        onClick={() =>
          onChange([...value, { workspace_id: free[0]!.id, role_id: defaultRole!.id }])
        }
      >
        <Plus className="h-3.5 w-3.5" /> Add workspace
      </Button>
    </div>
  );
}

// ── audit wording ────────────────────────────────────────────────────────

const ACTION_WORDS: Record<string, string> = {
  role_create: "created a role",
  role_update: "changed a role",
  role_delete: "deleted a role",
  workspace_create: "created a workspace",
  workspace_update: "changed a workspace",
  workspace_key_check: "checked a workspace's credentials",
  workspace_key_invalid: "— Google rejected a workspace's credentials",
  workspace_rotate_key: "replaced a workspace's service-account key",
  workspace_delete: "deleted a workspace",
  user_create: "added a user",
  user_update: "changed a user",
  user_memberships: "changed a user's workspaces",
  user_invite_link: "made an invite link",
  user_reset_link: "made a password reset link",
  user_disable: "disabled a user",
  user_enable: "enabled a user",
  user_unlock: "unlocked a user",
  user_sessions_revoke: "signed a user out everywhere",
  user_delete: "deleted a user",
  user_switch_workspace: "switched workspace",
  admin_create: "added an admin",
  admin_update: "changed an admin",
  admin_password_reset: "reset an admin's password",
  admin_invite_link: "made an admin invite link",
  admin_reset_link: "made an admin password reset link",
  admin_delete: "deleted an admin",
  user_login: "signed in",
  admin_login: "signed in to the admin console",
  user_logout: "signed out",
  admin_logout: "signed out of the admin console",
  user_logout_all: "signed out everywhere",
  admin_logout_all: "signed out everywhere",
  user_session_revoke: "signed out a session",
  admin_session_revoke: "signed out a session",
  user_password_change: "changed their password",
  admin_password_change: "changed their password",
  user_profile_update: "updated their profile",
  admin_profile_update: "updated their profile",
  user_link_accept: "accepted a link",
  admin_link_accept: "accepted a link",
  "connector.registered_by_tool_service": "registered a connector from the Tool Service",
};

export function describeAction(action: string): string {
  return ACTION_WORDS[action] ?? action.replace(/[._]+/g, " ");
}
