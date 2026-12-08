/**
 * Provider accounts: the Brev CLI login and the cloud API credentials. Status, login and logout,
 * org switching, instance listing, starting VMs, and picking an instance to fill a server's fields.
 *
 * Accounts are platform-wide on the backend (one row per provider). Account status runs the
 * provider's CLI or API, so its query key sits outside the server-list prefix and is not refreshed
 * by every server change. Stored non-secret values (AWS regions, for example) prefill the login
 * form. A cloud account in an error state still has stored credentials worth replacing or removing.
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, KeyRound, Loader2, LogOut, Play, RefreshCw } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import {
  remoteServersApi,
  type CloudInstance,
  type ProviderAccount,
  type ProviderField,
  type RemoteProvider,
} from "@/api/remoteServers";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

import { providerIconFor } from "./status";

export const ACCOUNTS_KEY = ["remote-accounts"] as const;

export function useProviderCatalog() {
  return useQuery({
    queryKey: ["remote-servers", "providers"],
    queryFn: remoteServersApi.providers,
    staleTime: 300_000,
  });
}

export function useProviderAccounts(enabled = true) {
  return useQuery({
    queryKey: ACCOUNTS_KEY,
    queryFn: remoteServersApi.accounts,
    enabled,
    staleTime: 30_000,
  });
}

export function useProviderAccount(provider: string | null | undefined) {
  const q = useProviderAccounts(!!provider);
  return { ...q, account: (q.data ?? []).find((a) => a.provider === provider) ?? null };
}

export function useAccountMutations(provider: string) {
  const qc = useQueryClient();
  const settle = (a: ProviderAccount) =>
    qc.setQueryData<ProviderAccount[]>(ACCOUNTS_KEY, (old) =>
      (old ?? [])
        .map((x) => (x.provider === a.provider ? a : x))
        .concat(old?.some((x) => x.provider === a.provider) ? [] : [a]),
    );
  const onError = (e: unknown) => toast.error(errorMessage(e));
  const login = useMutation({
    mutationFn: (body: { values: Record<string, string>; remember: boolean }) =>
      remoteServersApi.login(provider, body),
    onSuccess: (a) => {
      settle(a);
      toast.success(`Signed in${a.identity ? ` as ${a.identity}` : ""}.`);
    },
    onError,
  });
  const logout = useMutation({
    mutationFn: () => remoteServersApi.logout(provider),
    onSuccess: (a) => {
      settle(a);
      toast.success("Signed out.");
    },
    onError,
  });
  const setOrg = useMutation({
    mutationFn: (org: string) => remoteServersApi.setOrg(provider, org),
    onSuccess: (a, org) => {
      settle(a);
      toast.success(`Switched to ${org}.`);
    },
    onError,
  });
  const start = useMutation({
    mutationFn: (inst: CloudInstance) => remoteServersApi.start(provider, inst.ref),
    onSuccess: (a, inst) => {
      settle(a);
      toast.success(`Starting ${inst.name} — its address shows once it is running.`);
    },
    onError,
  });
  return { login, logout, setOrg, start };
}

export function useStartInstance(provider: string) {
  return useAccountMutations(provider).start;
}

export function stateMeta(state: string | null | undefined): { label: string; tone: string } {
  switch (state) {
    case "logged_in":
      return {
        label: "Signed in",
        tone: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
      };
    case "logged_out":
      return { label: "Not connected", tone: "border-border bg-muted text-muted-foreground" };
    case "not_installed":
      return {
        label: "CLI not installed",
        tone: "border-amber-500/30 bg-amber-500/10 text-amber-300",
      };
    case "error":
      return { label: "Error", tone: "border-red-500/30 bg-red-500/10 text-red-300" };
    default:
      return { label: state || "Unknown", tone: "border-border bg-muted text-muted-foreground" };
  }
}

export function AccountStateBadge({ state }: { state: string | null | undefined }) {
  const m = stateMeta(state);
  return (
    <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-medium", m.tone)}>
      {m.label}
    </span>
  );
}

function FieldControl({
  field,
  value,
  onChange,
}: {
  field: ProviderField;
  value: string;
  onChange: (v: string) => void;
}) {
  if (field.type === "textarea")
    return (
      <Textarea
        rows={4}
        className="font-mono text-xs"
        value={value}
        placeholder={field.placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  return (
    <Input
      type={field.secret || field.type === "password" ? "password" : "text"}
      autoComplete="off"
      value={value}
      placeholder={field.placeholder}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

export function AccountLoginDialog({
  open,
  onOpenChange,
  provider,
  account,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  provider: RemoteProvider;
  account: ProviderAccount | null | undefined;
}) {
  const spec = provider.account;
  const { login } = useAccountMutations(provider.id);
  const initial = useMemo(() => {
    const out: Record<string, string> = {};
    for (const f of spec?.fields ?? []) {
      const stored = account?.settings?.[f.key];
      out[f.key] =
        !f.secret && stored != null
          ? String(stored)
          : f.default != null && !f.secret
            ? String(f.default)
            : "";
    }
    return out;
  }, [spec, account]);
  const [values, setValues] = useState<Record<string, string>>(initial);
  const [remember, setRemember] = useState(spec?.kind !== "cli" || !!account?.token_saved);
  if (!spec) return null;
  const missing = spec.fields.filter((f) => f.required && !values[f.key]?.trim());
  const submit = () =>
    login.mutate(
      { values: Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim())), remember },
      {
        onSuccess: () => {
          setValues((v) =>
            Object.fromEntries(
              Object.keys(v).map((k) => [
                k,
                spec.fields.find((f) => f.key === k)?.secret ? "" : (v[k] ?? ""),
              ]),
            ),
          );
          onOpenChange(false);
        },
      },
    );
  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (o) setValues(initial);
        onOpenChange(o);
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{spec.label}</DialogTitle>
          <DialogDescription>
            {spec.description}{" "}
            {spec.console_url && (
              <a
                href={spec.console_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-0.5 underline"
              >
                Open console <ExternalLink className="h-3 w-3" />
              </a>
            )}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {spec.fields.map((f) => (
            <div key={f.key} className="space-y-1">
              <Label>
                {f.label}
                {f.required && <span className="text-red-400"> *</span>}
              </Label>
              <FieldControl
                field={f}
                value={values[f.key] ?? ""}
                onChange={(v) => setValues((s) => ({ ...s, [f.key]: v }))}
              />
              {f.help && <p className="text-xs text-muted-foreground">{f.help}</p>}
            </div>
          ))}
          {spec.kind === "cli" ? (
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={remember} onCheckedChange={(c) => setRemember(c === true)} />
              Remember the token so provisioning can sign in again when the CLI session expires
            </label>
          ) : (
            <p className="text-xs text-muted-foreground">
              Credentials are stored encrypted on the platform; they are never shown again.
            </p>
          )}
        </div>
        <DialogFooter>
          <Button disabled={!!missing.length || login.isPending} onClick={submit}>
            {login.isPending ? <Loader2 className="animate-spin" /> : <KeyRound />} Sign in
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export const instanceSummary = (i: CloudInstance) =>
  [i.state, i.public_ip ?? i.private_ip, i.location].filter(Boolean).join(" · ");

/** Whether an instance is the one a server's config points at, by the account's `match` keys. */
export function matchInstance(
  i: CloudInstance,
  config: Record<string, unknown>,
  match: string[],
): boolean {
  const keys = match.length ? match : ["instance_name"];
  const known = keys.filter((k) => config[k] != null && config[k] !== "");
  if (!known.length) return false;
  return known.every((k) => String(i.config[k] ?? "") === String(config[k]));
}

export function AccountRow({
  provider,
  account,
}: {
  provider: RemoteProvider;
  account: ProviderAccount | undefined;
}) {
  const [loginOpen, setLoginOpen] = useState(false);
  const m = useAccountMutations(provider.id);
  const spec = provider.account;
  if (!spec) return null;
  const signedIn = account?.state === "logged_in";
  const instances = account?.instances ?? [];
  return (
    <div className="space-y-2 rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-primary">{providerIconFor(provider.id)}</span>
        <span className="font-medium">{spec.label}</span>
        <AccountStateBadge state={account?.state} />
        {account?.identity && (
          <span className="truncate text-xs text-muted-foreground">{account.identity}</span>
        )}
        <span className="ml-auto flex gap-1">
          {(!signedIn || account?.state === "error") && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setLoginOpen(true)}
              disabled={account?.state === "not_installed"}
            >
              <KeyRound /> {account?.token_saved ? "Replace credentials" : "Sign in"}
            </Button>
          )}
          {(signedIn || account?.token_saved) && (
            <Button
              size="sm"
              variant="ghost"
              disabled={m.logout.isPending}
              onClick={() => m.logout.mutate()}
            >
              {m.logout.isPending ? <Loader2 className="animate-spin" /> : <LogOut />}{" "}
              {spec.kind === "cli" ? "Sign out" : "Remove"}
            </Button>
          )}
        </span>
      </div>
      {account?.detail && (
        <p
          className={cn(
            "text-xs",
            account.state === "error" ? "text-red-400" : "text-muted-foreground",
          )}
        >
          {account.detail}
        </p>
      )}
      {spec.kind === "cli" && signedIn && !!account?.orgs?.length && (
        <div className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">Organisation</span>
          <Select value={account.org ?? ""} onValueChange={(v) => m.setOrg.mutate(v)}>
            <SelectTrigger className="h-8 w-56">
              <SelectValue placeholder="Choose" />
            </SelectTrigger>
            <SelectContent>
              {account.orgs.map((o) => (
                <SelectItem key={o.id} value={o.name}>
                  {o.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      )}
      {signedIn && instances.length > 0 && (
        <ul className="divide-y divide-border rounded-md border border-border text-sm">
          {instances.map((i) => (
            <li key={i.ref} className="flex items-center gap-2 px-2.5 py-1.5">
              <span className="font-mono text-xs">{i.name}</span>
              <span className="text-xs text-muted-foreground">{instanceSummary(i)}</span>
              {spec.kind === "api" && /STOP|TERMINATED|DEALLOCATED|OFF/i.test(i.state) && (
                <Button
                  size="sm"
                  variant="ghost"
                  className="ml-auto h-7"
                  disabled={m.start.isPending}
                  onClick={() => m.start.mutate(i)}
                >
                  <Play /> Start
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      <AccountLoginDialog
        open={loginOpen}
        onOpenChange={setLoginOpen}
        provider={provider}
        account={account}
      />
    </div>
  );
}

export function ProviderAccountsPanel() {
  const qc = useQueryClient();
  const catalog = useProviderCatalog();
  const accounts = useProviderAccounts();
  const withAccounts = (catalog.data?.providers ?? []).filter((p) => p.account);
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <h2 className="text-base font-semibold">Provider accounts</h2>
        <p className="text-xs text-muted-foreground">
          One sign-in per provider, shared by every server of that provider.
        </p>
        <Button
          size="icon"
          variant="ghost"
          className="ml-auto h-8 w-8"
          aria-label="Refresh"
          disabled={accounts.isFetching}
          onClick={() => void qc.invalidateQueries({ queryKey: ACCOUNTS_KEY })}
        >
          <RefreshCw className={accounts.isFetching ? "animate-spin" : ""} />
        </Button>
      </div>
      {accounts.isLoading ? (
        <Loader2 className="h-4 w-4 animate-spin" />
      ) : (
        <div className="grid gap-2 lg:grid-cols-2">
          {withAccounts.map((p) => (
            <AccountRow
              key={p.id}
              provider={p}
              account={(accounts.data ?? []).find((a) => a.provider === p.id)}
            />
          ))}
        </div>
      )}
    </div>
  );
}

/** In the server form: the provider's account and what it lets the platform do. */
export function AccountNotice({ provider }: { provider: RemoteProvider }) {
  const { account, isLoading } = useProviderAccount(provider.account ? provider.id : null);
  const [open, setOpen] = useState(false);
  if (!provider.account) return null;
  if (isLoading)
    return <p className="text-xs text-muted-foreground">Checking the {provider.account.label}…</p>;
  if (account?.state === "logged_in")
    return (
      <p className="text-xs text-emerald-300">
        {provider.account.label}: signed in{account.identity ? ` as ${account.identity}` : ""}.
      </p>
    );
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-md border border-border bg-muted/30 p-2 text-xs">
      <AccountStateBadge state={account?.state} />
      <span className="flex-1 text-muted-foreground">
        {account?.detail || provider.account.description}
      </span>
      <Button
        size="sm"
        variant="outline"
        className="h-7"
        onClick={() => setOpen(true)}
        disabled={account?.state === "not_installed"}
      >
        <KeyRound /> Sign in
      </Button>
      <AccountLoginDialog
        open={open}
        onOpenChange={setOpen}
        provider={provider}
        account={account}
      />
    </div>
  );
}

/** Pick one of the account's instances to fill the server's fields (host, ids). */
export function InstancePicker({
  provider,
  config,
  onPick,
}: {
  provider: RemoteProvider;
  config: Record<string, unknown>;
  onPick: (i: CloudInstance) => void;
}) {
  const { account } = useProviderAccount(provider.account ? provider.id : null);
  const start = useStartInstance(provider.id);
  const instances = account?.instances ?? [];
  if (!provider.account || account?.state !== "logged_in" || !instances.length) return null;
  const match = provider.account.match;
  return (
    <div className="space-y-1">
      <Label>Fill from an instance</Label>
      <ul className="max-h-48 divide-y divide-border overflow-y-auto rounded-md border border-border text-sm">
        {instances.map((i) => {
          const current = matchInstance(i, config, match);
          return (
            <li
              key={i.ref}
              className={cn("flex items-center gap-2 px-2.5 py-1.5", current && "bg-primary/10")}
            >
              <button type="button" className="min-w-0 flex-1 text-left" onClick={() => onPick(i)}>
                <span className="font-mono text-xs">{i.name}</span>{" "}
                <span className="text-xs text-muted-foreground">{instanceSummary(i)}</span>
              </button>
              {provider.account?.kind === "api" &&
                /STOP|TERMINATED|DEALLOCATED|OFF/i.test(i.state) && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-7"
                    disabled={start.isPending}
                    onClick={() => start.mutate(i)}
                  >
                    <Play /> Start
                  </Button>
                )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
