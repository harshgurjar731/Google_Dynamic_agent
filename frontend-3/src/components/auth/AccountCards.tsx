/**
 * The account cards shared by `/account` and `/admin/account`: profile, password and active
 * sessions. Callers pass the API functions (`authApi` or `adminApi`).
 */
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Laptop, Loader2, LogOut, Monitor, Smartphone, Tablet } from "lucide-react";
import { toast } from "sonner";

import type { SessionRow } from "@/api/auth";
import { errorMessage } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { formatRelative } from "@/lib/status";

import { FormError, PasswordField, PasswordMatch } from "./AuthParts";

export function Card({
  title,
  description,
  children,
  action,
}: {
  title: string;
  description?: ReactNode;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <section className="rounded-xl border border-border bg-card p-5">
      <div className="mb-4 flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold">{title}</h3>
          {description && <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

export function ProfileCard({
  email,
  name,
  onSave,
}: {
  email: string;
  name: string;
  onSave?: ((name: string) => Promise<unknown>) | undefined;
}) {
  const qc = useQueryClient();
  const [value, setValue] = useState(name);
  useEffect(() => setValue(name), [name]);
  const save = useMutation({
    mutationFn: () => onSave!(value.trim()),
    onSuccess: async () => {
      toast.success("Name updated");
      await qc.invalidateQueries({ queryKey: ["auth", "session"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card title="Profile">
      <div className="space-y-3">
        <div className="space-y-1.5">
          <Label>Email</Label>
          <Input value={email} disabled />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="profile-name">Name</Label>
          <div className="flex gap-2">
            <Input
              id="profile-name"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              disabled={!onSave}
            />
            {onSave && (
              <Button
                onClick={() => save.mutate()}
                disabled={save.isPending || !value.trim() || value.trim() === name}
              >
                {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                Save
              </Button>
            )}
          </div>
        </div>
      </div>
    </Card>
  );
}

export function PasswordCard({
  onChange,
}: {
  onChange: (current: string, next: string) => Promise<unknown>;
}) {
  const qc = useQueryClient();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const change = useMutation({
    mutationFn: () => onChange(current, next),
    onSuccess: async () => {
      toast.success("Password changed. Your other sessions were signed out.");
      setCurrent("");
      setNext("");
      setConfirm("");
      await qc.invalidateQueries({ queryKey: ["auth"] });
    },
    onError: (e) => setError(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (next.length < 8) return setError("Use at least 8 characters.");
    if (next !== confirm) return setError("The passwords don't match.");
    change.mutate();
  };
  return (
    <Card title="Password" description="Changing it signs out your other sessions.">
      <form onSubmit={submit} className="space-y-3">
        <PasswordField label="Current password" value={current} onChange={setCurrent} />
        <PasswordField
          label="New password"
          value={next}
          onChange={setNext}
          showStrength
          autoComplete="new-password"
        />
        <PasswordField
          label="Confirm new password"
          value={confirm}
          onChange={setConfirm}
          autoComplete="new-password"
        />
        <PasswordMatch password={next} confirm={confirm} />
        <FormError message={error} />
        <Button type="submit" disabled={change.isPending || !current || !next}>
          {change.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
          Change password
        </Button>
      </form>
    </Card>
  );
}

export function deviceIcon(ua: string | null | undefined) {
  const s = (ua ?? "").toLowerCase();
  if (/ipad|tablet/.test(s)) return Tablet;
  if (/mobile|iphone|android/.test(s)) return Smartphone;
  if (/macintosh|windows|linux|cros/.test(s)) return Laptop;
  return Monitor;
}

export function describeAgent(ua: string | null | undefined): string {
  const s = ua ?? "";
  if (!s) return "Unknown device";
  const browser = /Edg\//.test(s)
    ? "Edge"
    : /OPR\//.test(s)
      ? "Opera"
      : /Firefox\//.test(s)
        ? "Firefox"
        : /Chrome\//.test(s)
          ? "Chrome"
          : /Safari\//.test(s)
            ? "Safari"
            : /curl|python|httpx|axios/i.test(s)
              ? "API client"
              : "Browser";
  const os = /Windows/.test(s)
    ? "Windows"
    : /iPhone|iPad/.test(s)
      ? "iOS"
      : /Mac OS X|Macintosh/.test(s)
        ? "macOS"
        : /Android/.test(s)
          ? "Android"
          : /CrOS/.test(s)
            ? "ChromeOS"
            : /Linux/.test(s)
              ? "Linux"
              : "";
  return os ? `${browser} on ${os}` : browser;
}

function rows(data: { sessions: SessionRow[] } | SessionRow[] | undefined): SessionRow[] {
  if (!data) return [];
  return Array.isArray(data) ? data : (data.sessions ?? []);
}

export function SessionsCard({
  queryKey,
  list,
  revoke,
}: {
  queryKey: readonly unknown[];
  list: () => Promise<{ sessions: SessionRow[] } | SessionRow[]>;
  revoke: (publicId: string) => Promise<unknown>;
}) {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey, queryFn: list });
  const drop = useMutation({
    mutationFn: revoke,
    onSuccess: async () => {
      toast.success("Session signed out");
      await qc.invalidateQueries({ queryKey });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const sessions = rows(data);
  return (
    <Card title="Active sessions" description="Where you are signed in.">
      {isLoading ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading…
        </p>
      ) : (
        <ul className="divide-y divide-border">
          {sessions.map((s) => {
            const Icon = deviceIcon(s.user_agent);
            return (
              <li key={s.public_id} className="flex items-center gap-3 py-2.5">
                <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm">
                    {describeAgent(s.user_agent)}
                    {s.current && <span className="ml-2 text-[11px] text-green">This device</span>}
                  </p>
                  <p className="text-[11px] text-muted-foreground">
                    {s.ip ? `${s.ip} · ` : ""}
                    {s.last_seen_at
                      ? `active ${formatRelative(s.last_seen_at)}`
                      : s.created_at
                        ? `signed in ${formatRelative(s.created_at)}`
                        : ""}
                  </p>
                </div>
                {!s.current && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => drop.mutate(s.public_id)}
                    disabled={drop.isPending}
                    aria-label="Sign out this session"
                  >
                    <LogOut className="h-3.5 w-3.5" /> Sign out
                  </Button>
                )}
              </li>
            );
          })}
          {!sessions.length && <li className="py-2 text-sm text-muted-foreground">No sessions.</li>}
        </ul>
      )}
    </Card>
  );
}
