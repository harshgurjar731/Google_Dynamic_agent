/**
 * Adds a vault entry, or replaces an entry's value. Shared by Settings → Vault, the build
 * prerequisites, the run prerequisites and the connector credentials, so a credential is always
 * entered the same way: once, into the vault, encrypted, and never shown again.
 *
 * - The caller receives the saved entry, never the value.
 * - The form resets to the preset each time it opens.
 * - When the backend wants a vault admin token and this tab has none, the save answers 401; the
 *   dialog asks for the token, stores it in sessionStorage and retries.
 */
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Lock } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { vaultApi, vaultToken, type VaultSecret } from "@/api/vault";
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

export interface VaultSecretPreset {
  name?: string | undefined;
  label?: string | undefined;
  kind?: string | undefined;
  service?: string | undefined;
  description?: string | undefined;
  sensitive?: boolean | undefined;
  origin?: string | undefined;
  origin_ref?: string | null | undefined;
  /** Replace this existing entry's value instead of creating one. */
  replace?: Pick<VaultSecret, "id" | "name"> | undefined;
}

function isUnauthorised(e: unknown): boolean {
  return (e as { response?: { status?: number } } | null)?.response?.status === 401;
}

const NAME_RE = /^[A-Z][A-Z0-9_]{1,80}$/;

export function VaultSecretDialog({
  open,
  onOpenChange,
  preset,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  preset?: VaultSecretPreset | undefined;
  onSaved?: ((secret: VaultSecret) => void) | undefined;
}) {
  const qc = useQueryClient();
  const overview = useQuery({ queryKey: ["vault"], queryFn: vaultApi.overview, enabled: open });
  const [name, setName] = useState("");
  const [label, setLabel] = useState("");
  const [kind, setKind] = useState("api_key");
  const [value, setValue] = useState("");
  const [sensitive, setSensitive] = useState(true);
  const [description, setDescription] = useState("");
  const [token, setToken] = useState("");
  const [needToken, setNeedToken] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setName(preset?.replace?.name ?? preset?.name ?? "");
    setLabel(preset?.label ?? "");
    setKind(preset?.kind ?? "api_key");
    setValue("");
    setSensitive(preset?.sensitive ?? true);
    setDescription(preset?.description ?? "");
    setToken("");
    setNeedToken(false);
  }, [open, preset]);

  const replacing = !!preset?.replace;
  const save = async () => {
    setBusy(true);
    try {
      if (needToken && token) vaultToken.set(token.trim());
      const saved = replacing
        ? await vaultApi.setValue(preset!.replace!.id, value)
        : await vaultApi.create({
            name: name.trim(),
            value,
            label: label.trim() || null,
            kind,
            description,
            sensitive,
            ...(preset?.service ? { service: preset.service } : {}),
            ...(preset?.origin ? { origin: preset.origin } : {}),
            ...(preset?.origin_ref ? { origin_ref: preset.origin_ref } : {}),
          });
      setValue("");
      toast.success(replacing ? "Value replaced." : `Saved ${saved.name} to the vault.`);
      void qc.invalidateQueries({ queryKey: ["vault"] });
      onSaved?.(saved);
      onOpenChange(false);
    } catch (e) {
      if (isUnauthorised(e)) {
        setNeedToken(true);
        if (needToken) toast.error("That admin token was not accepted.");
      } else toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const disabled = overview.data && !overview.data.enabled;
  const ok = !!value && (replacing || NAME_RE.test(name.trim())) && (!needToken || !!token.trim());
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>
            {replacing ? `Replace ${preset?.replace?.name}` : "Add to the vault"}
          </DialogTitle>
          <DialogDescription>
            Stored encrypted. It is never shown again — only a hint.
          </DialogDescription>
        </DialogHeader>
        {disabled ? (
          <p className="text-sm text-amber-300">The vault is turned off on this server.</p>
        ) : (
          <div className="space-y-3">
            {!replacing && (
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label>Name</Label>
                  <Input
                    value={name}
                    onChange={(e) => setName(e.target.value.toUpperCase())}
                    className="font-mono"
                    placeholder="STRIPE_API_KEY"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>Kind</Label>
                  <select
                    className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
                    value={kind}
                    onChange={(e) => setKind(e.target.value)}
                  >
                    {Object.entries(
                      overview.data?.kinds ?? {
                        api_key: { label: "API key" },
                        password: { label: "Password" },
                        token: { label: "Access token" },
                        url: { label: "URL" },
                        config: { label: "Setting" },
                        other: { label: "Other secret" },
                      },
                    ).map(([k, meta]) => (
                      <option key={k} value={k}>
                        {meta.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            )}
            {!replacing && (
              <div className="space-y-1.5">
                <Label>Label</Label>
                <Input
                  value={label}
                  onChange={(e) => setLabel(e.target.value)}
                  placeholder="Stripe (production)"
                />
              </div>
            )}
            <div className="space-y-1.5">
              <Label>Value</Label>
              {sensitive ? (
                <Input
                  type="password"
                  autoComplete="off"
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                />
              ) : (
                <Textarea value={value} onChange={(e) => setValue(e.target.value)} rows={2} />
              )}
            </div>
            {!replacing && (
              <>
                <label className="flex items-center gap-2 text-sm">
                  <Switch checked={sensitive} onCheckedChange={setSensitive} /> Sensitive (never
                  shown again)
                </label>
                <div className="space-y-1.5">
                  <Label>Description</Label>
                  <Input value={description} onChange={(e) => setDescription(e.target.value)} />
                </div>
              </>
            )}
            {needToken && (
              <div className="space-y-1.5 rounded-md border border-amber-500/30 bg-amber-500/10 p-3">
                <p className="flex items-center gap-1.5 text-sm text-amber-200">
                  <Lock className="h-3.5 w-3.5" /> The vault is locked — enter its admin token to
                  save.
                </p>
                <Input
                  type="password"
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                  placeholder="Vault admin token"
                />
              </div>
            )}
          </div>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={() => void save()} disabled={!ok || busy || !!disabled}>
            {busy && <Loader2 className="animate-spin" />} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
