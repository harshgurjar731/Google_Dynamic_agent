/**
 * The add/edit form for a remote server, rendered from the backend provider catalog
 * (`/api/remote-servers/providers`). Creating is a wizard: choose purpose and provider, then the
 * connection details. Editing is a single column.
 *
 * Secret fields left blank on edit keep the stored value, following the backend's ""/None/value
 * semantics ("" keeps, null clears, a value replaces). Provisioned providers (Brev) have nothing to
 * test before saving, because the host and key come from provisioning.
 */
import { useMemo, useState, type ReactNode } from "react";
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  FlaskConical,
  Info,
  Loader2,
  Lock,
  Save,
} from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import {
  remoteServersApi,
  type CheckResult,
  type CloudInstance,
  type CreatedServer,
  type ProviderField,
  type RemoteProvider,
  type RemoteServer,
  type ServerPurpose,
} from "@/api/remoteServers";
import { Button } from "@/components/ui/button";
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

import { CheckReportView } from "./CheckReportView";
import { AccountNotice, InstancePicker, useProviderCatalog } from "./ProviderAccounts";
import { PURPOSE_LABEL, providerIconFor } from "./status";

type Values = Record<string, string>;

/** The provider's defaults as form strings. */
export function defaultsFor(provider: RemoteProvider | null | undefined): Values {
  const out: Values = {};
  for (const f of provider?.fields ?? [])
    out[f.key] = f.default != null && !f.secret ? String(f.default) : "";
  return out;
}

/** `show_if`: every key must equal the value, or be one of the listed values. */
export function isVisible(field: ProviderField, values: Values): boolean {
  if (!field.show_if) return true;
  return Object.entries(field.show_if).every(([k, want]) =>
    Array.isArray(want) ? want.includes(values[k] ?? "") : (values[k] ?? "") === String(want),
  );
}

/** Shown up front; the rest sits under "More settings". */
export const isPrimary = (f: ProviderField) =>
  f.required || f.group === "connection" || f.key === "auth_method" || f.key === "auth_type";

function ProvisionedKey() {
  return (
    <p className="flex items-start gap-1.5 rounded-md border border-border bg-muted/30 p-2 text-xs text-muted-foreground">
      <Info className="mt-px h-3.5 w-3.5 shrink-0" /> The host, port and key are filled in by
      provisioning. Save the server, and the platform creates or finds the instance and connects to
      it.
    </p>
  );
}

function SecretsNote({ editing }: { editing: boolean }) {
  return (
    <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
      <Lock className="mt-px h-3.5 w-3.5 shrink-0" />
      {editing
        ? "Secrets are stored encrypted and never shown. Leave a secret blank to keep it."
        : "Secrets are stored encrypted and never shown again."}
    </p>
  );
}

function Summary({ purpose, provider }: { purpose: ServerPurpose; provider: RemoteProvider }) {
  return (
    <div className="flex items-center gap-2 rounded-md border border-border bg-muted/30 px-3 py-2 text-sm">
      <span className="text-primary">{providerIconFor(provider.id)}</span>
      <span className="font-medium">{provider.label}</span>
      <span className="text-muted-foreground">· {PURPOSE_LABEL[purpose]}</span>
    </div>
  );
}

function ChoiceCard({
  active,
  onClick,
  icon,
  title,
  description,
}: {
  active: boolean;
  onClick: () => void;
  icon?: ReactNode;
  title: string;
  description?: string | undefined;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "flex items-start gap-3 rounded-lg border p-3 text-left transition",
        active ? "border-primary bg-primary/10" : "border-border hover:border-primary/40",
      )}
    >
      {icon && <span className="mt-0.5 text-primary">{icon}</span>}
      <span className="min-w-0">
        <span className="block font-medium">{title}</span>
        {description && <span className="block text-xs text-muted-foreground">{description}</span>}
      </span>
      {active && <CheckCircle2 className="ml-auto h-4 w-4 shrink-0 text-primary" />}
    </button>
  );
}

function FieldInput({
  field,
  value,
  onChange,
  stored,
}: {
  field: ProviderField;
  value: string;
  onChange: (v: string) => void;
  stored: boolean;
}) {
  const placeholder = field.secret && stored ? "Stored — leave blank to keep" : field.placeholder;
  if (field.type === "select")
    return (
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger>
          <SelectValue placeholder="Choose" />
        </SelectTrigger>
        <SelectContent>
          {(field.options ?? []).map((o) => (
            <SelectItem key={o.value} value={o.value}>
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    );
  if (field.type === "textarea")
    return (
      <Textarea
        rows={field.secret ? 5 : 3}
        className="font-mono text-xs"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  return (
    <Input
      type={
        field.secret || field.type === "password"
          ? "password"
          : field.type === "number"
            ? "number"
            : "text"
      }
      autoComplete="off"
      value={value}
      placeholder={placeholder}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

function Field({
  field,
  values,
  setValue,
  storedSecrets,
  cleared,
  toggleClear,
}: {
  field: ProviderField;
  values: Values;
  setValue: (k: string, v: string) => void;
  storedSecrets: string[];
  cleared: Set<string>;
  toggleClear: (k: string) => void;
}) {
  const stored = storedSecrets.includes(field.key);
  return (
    <div className="space-y-1">
      <div className="flex items-center gap-2">
        <Label>
          {field.label}
          {field.required && <span className="text-red-400"> *</span>}
        </Label>
        {field.secret && stored && (
          <button
            type="button"
            className={cn(
              "ml-auto text-[11px] underline",
              cleared.has(field.key) ? "text-red-400" : "text-muted-foreground",
            )}
            onClick={() => toggleClear(field.key)}
          >
            {cleared.has(field.key) ? "Will be removed — undo" : "Remove stored value"}
          </button>
        )}
      </div>
      <FieldInput
        field={field}
        value={values[field.key] ?? ""}
        onChange={(v) => setValue(field.key, v)}
        stored={stored && !cleared.has(field.key)}
      />
      {field.help && <p className="text-xs text-muted-foreground">{field.help}</p>}
    </div>
  );
}

export function ServerForm({
  server,
  defaultPurpose,
  onSaved,
  onCancel,
}: {
  server?: RemoteServer | undefined;
  defaultPurpose?: ServerPurpose | undefined;
  onSaved?: ((server: CreatedServer) => void) | undefined;
  onCancel?: (() => void) | undefined;
}) {
  const editing = !!server;
  const catalog = useProviderCatalog();
  const [step, setStep] = useState<1 | 2>(editing ? 2 : 1);
  const [purpose, setPurpose] = useState<ServerPurpose>(
    server?.purpose ?? defaultPurpose ?? "workflow",
  );
  const [providerId, setProviderId] = useState<string>(server?.provider ?? "");
  const provider = catalog.data?.providers.find((p) => p.id === providerId) ?? null;
  const [name, setName] = useState(server?.name ?? "");
  const [description, setDescription] = useState(server?.description ?? "");
  const initial = useMemo(() => {
    const v = defaultsFor(provider);
    for (const [k, val] of Object.entries(server?.config ?? {}))
      if (val != null && typeof val !== "object") v[k] = String(val);
    return v;
  }, [provider, server]);
  const [values, setValues] = useState<Values>({});
  const [touchedProvider, setTouchedProvider] = useState<string | null>(null);
  if (provider && touchedProvider !== provider.id) {
    setTouchedProvider(provider.id);
    setValues(initial);
  }
  const [cleared, setCleared] = useState<Set<string>>(new Set());
  const [more, setMore] = useState(false);
  const [report, setReport] = useState<CheckResult | null>(null);
  const [busy, setBusy] = useState<null | "test" | "save">(null);

  const setValue = (k: string, v: string) => {
    setValues((s) => ({ ...s, [k]: v }));
    setReport(null);
  };
  const toggleClear = (k: string) =>
    setCleared((s) => {
      const n = new Set(s);
      if (n.has(k)) n.delete(k);
      else n.add(k);
      return n;
    });

  const providers = (catalog.data?.providers ?? []).filter((p) => p.purposes.includes(purpose));
  const visible = (provider?.fields ?? []).filter((f) => isVisible(f, values));
  const primary = visible.filter(isPrimary);
  const secondary = visible.filter((f) => !isPrimary(f));
  const storedSecrets = server?.secrets_set ?? [];
  const missing = visible.filter(
    (f) =>
      f.required &&
      !(values[f.key] ?? "").trim() &&
      !(f.secret && storedSecrets.includes(f.key) && !cleared.has(f.key)),
  );

  const payload = () => {
    const config: Record<string, unknown> = {};
    const secrets: Record<string, string | null> = {};
    for (const f of provider?.fields ?? []) {
      const v = values[f.key] ?? "";
      if (f.secret) {
        if (cleared.has(f.key)) secrets[f.key] = null;
        else if (v.trim()) secrets[f.key] = v;
        else if (editing) secrets[f.key] = ""; // keep the stored value
      } else if (v !== "") config[f.key] = f.type === "number" ? Number(v) : v;
      else if (editing) config[f.key] = null;
    }
    return { name: name.trim(), description, purpose, provider: providerId, config, secrets };
  };

  const test = async () => {
    setBusy("test");
    try {
      const r = await remoteServersApi.test({
        ...payload(),
        ...(server ? { server_id: server.id } : {}),
      });
      setReport(r);
      if (r.status === "healthy") toast.success("Everything checks out.");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    setBusy("save");
    try {
      const body = payload();
      const saved = server
        ? await remoteServersApi.update(server.id, body)
        : await remoteServersApi.create({ ...body, initial_check: report });
      toast.success(server ? `Saved ${saved.name}.` : `Added ${saved.name}.`);
      if ((saved as CreatedServer).provision_error)
        toast.warning((saved as CreatedServer).provision_error!);
      setValues((v) =>
        Object.fromEntries(
          Object.entries(v).map(([k, val]) => [
            k,
            provider?.fields.find((f) => f.key === k)?.secret ? "" : val,
          ]),
        ),
      );
      setCleared(new Set());
      onSaved?.(saved);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  const pickInstance = (i: CloudInstance) => {
    setValues((s) => {
      const next = { ...s };
      for (const [k, v] of Object.entries(i.config))
        if (v != null && (provider?.fields ?? []).some((f) => f.key === k)) next[k] = String(v);
      if (i.public_ip) next["host"] = i.public_ip;
      return next;
    });
    if (!name.trim()) setName(i.name);
    setReport(null);
  };

  if (catalog.isLoading) return <Loader2 className="h-5 w-5 animate-spin" />;
  if (!catalog.data) return <p className="text-sm text-red-400">{errorMessage(catalog.error)}</p>;

  if (step === 1)
    return (
      <div className="space-y-5">
        <div className="space-y-2">
          <Label>What is it for?</Label>
          <div className="grid gap-2 sm:grid-cols-2">
            {(Object.keys(catalog.data.purposes) as ServerPurpose[]).map((p) => (
              <ChoiceCard
                key={p}
                active={purpose === p}
                title={catalog.data.purposes[p].label}
                description={catalog.data.purposes[p].description}
                onClick={() => {
                  setPurpose(p);
                  if (provider && !provider.purposes.includes(p)) setProviderId("");
                }}
              />
            ))}
          </div>
        </div>
        <div className="space-y-2">
          <Label>Where is it?</Label>
          <div className="grid gap-2 sm:grid-cols-2">
            {providers.map((p) => (
              <ChoiceCard
                key={p.id}
                active={providerId === p.id}
                icon={providerIconFor(p.id)}
                title={p.label}
                description={p.description}
                onClick={() => setProviderId(p.id)}
              />
            ))}
          </div>
        </div>
        <div className="flex justify-end gap-2">
          {onCancel && (
            <Button variant="ghost" onClick={onCancel}>
              Cancel
            </Button>
          )}
          <Button disabled={!provider} onClick={() => setStep(2)}>
            Next <ArrowRight />
          </Button>
        </div>
      </div>
    );

  if (!provider) return <p className="text-sm text-red-400">Unknown provider “{providerId}”.</p>;
  const fieldProps = { values, setValue, storedSecrets, cleared, toggleClear };

  return (
    <div className="space-y-4">
      {!editing && <Summary purpose={purpose} provider={provider} />}
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label>
            Name<span className="text-red-400"> *</span>
          </Label>
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="prod-worker-1"
          />
        </div>
        <div className="space-y-1">
          <Label>Description</Label>
          <Input value={description} onChange={(e) => setDescription(e.target.value)} />
        </div>
      </div>
      <AccountNotice provider={provider} />
      <InstancePicker provider={provider} config={values} onPick={pickInstance} />
      {provider.provisioned && <ProvisionedKey />}
      {!!provider.hints?.length && (
        <ul className="ml-4 list-disc text-xs text-muted-foreground">
          {provider.hints.map((h) => (
            <li key={h}>{h}</li>
          ))}
        </ul>
      )}
      <div className="space-y-3">
        {primary.map((f) => (
          <Field key={f.key} field={f} {...fieldProps} />
        ))}
      </div>
      {secondary.length > 0 && (
        <div>
          <button
            type="button"
            className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
            onClick={() => setMore((m) => !m)}
          >
            <ChevronDown className={cn("h-4 w-4 transition", more && "rotate-180")} /> More settings
            ({secondary.length})
          </button>
          {more && (
            <div className="mt-3 space-y-3">
              {secondary.map((f) => (
                <Field key={f.key} field={f} {...fieldProps} />
              ))}
            </div>
          )}
        </div>
      )}
      <SecretsNote editing={editing} />
      {report && <CheckReportView report={report} />}
      <div className="flex flex-wrap items-center gap-2">
        {!editing && (
          <Button variant="ghost" onClick={() => setStep(1)}>
            <ArrowLeft /> Back
          </Button>
        )}
        {onCancel && editing && (
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <span className="ml-auto" />
        {missing.length > 0 && (
          <span className="text-xs text-muted-foreground">
            Fill in: {missing.map((f) => f.label).join(", ")}
          </span>
        )}
        {!provider.provisioned && (
          <Button
            variant="outline"
            disabled={!!busy || missing.length > 0}
            onClick={() => void test()}
          >
            {busy === "test" ? <Loader2 className="animate-spin" /> : <FlaskConical />} Test
            connection
          </Button>
        )}
        <Button disabled={!!busy || !name.trim() || missing.length > 0} onClick={() => void save()}>
          {busy === "save" ? <Loader2 className="animate-spin" /> : <Save />}{" "}
          {editing ? "Save" : provider.provisioned ? "Save & provision" : "Add server"}
        </Button>
      </div>
    </div>
  );
}
