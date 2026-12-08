/**
 * The dialog for creating an agent by hand: name, description, instructions, model, guardrails
 * and rules (with suggestions). The model opens on the configured default, which may arrive
 * after the first render. The caller creates the agent (`agentsApi.create`).
 */
import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";

import type { AgentInput } from "@/api/agents";
import { rulesApi } from "@/api/rules";
import { RuleSelector } from "@/components/rules/RuleSelector";
import { ModelPicker } from "@/components/shared/ModelPicker";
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
import { Textarea } from "@/components/ui/textarea";
import { useModelConfig } from "@/lib/models";
import type { GuardrailConfig, RuleRef } from "@/types";

import { GuardrailEditor } from "./GuardrailEditor";

export function CreateAgentModal({
  open,
  onOpenChange,
  onCreate,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreate: (body: AgentInput) => Promise<unknown>;
}) {
  const models = useModelConfig();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [instructions, setInstructions] = useState("");
  const [model, setModel] = useState("");
  const [touchedModel, setTouchedModel] = useState(false);
  const [guardrails, setGuardrails] = useState<GuardrailConfig[] | null>(null);
  const [rules, setRules] = useState<RuleRef[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setName("");
    setDescription("");
    setInstructions("");
    setGuardrails(null);
    setRules([]);
    setTouchedModel(false);
  }, [open]);
  // The configured default may load after the dialog opens.
  useEffect(() => {
    if (open && !touchedModel) setModel(models.defaultAgentModel);
  }, [open, touchedModel, models.defaultAgentModel]);

  const submit = async () => {
    setBusy(true);
    try {
      await onCreate({
        name: name.trim(),
        description: description.trim() || null,
        instructions,
        model,
        guardrails,
        rules,
      });
      onOpenChange(false);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="custom-scrollbar max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>New agent</DialogTitle>
          <DialogDescription>
            Tools, connectors and knowledge can be added on the agent's page.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Name</Label>
              <Input value={name} onChange={(e) => setName(e.target.value)} autoFocus />
            </div>
            <div className="space-y-1.5">
              <Label>Model</Label>
              <ModelPicker
                value={model}
                onChange={(v) => {
                  setTouchedModel(true);
                  setModel(v);
                }}
                choices={models.choices}
                catalog={models.allModels}
              />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label>Description</Label>
            <Input value={description} onChange={(e) => setDescription(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label>Instructions</Label>
            <Textarea
              rows={7}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
            />
          </div>
          <details className="rounded-lg border border-border p-3">
            <summary className="cursor-pointer text-sm font-medium">
              Safety Guardrails (Moderation)
            </summary>
            <div className="mt-3">
              <GuardrailEditor value={guardrails} onChange={setGuardrails} />
            </div>
          </details>
          <details className="rounded-lg border border-border p-3">
            <summary className="cursor-pointer text-sm font-medium">Rules</summary>
            <div className="mt-3">
              <RuleSelector
                value={rules}
                onChange={setRules}
                scope="agent"
                suggest={() =>
                  rulesApi.suggest({ scope: "agent", name, description, instructions, model })
                }
              />
            </div>
          </details>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={() => void submit()} disabled={busy || !name.trim()}>
            {busy && <Loader2 className="animate-spin" />} Create agent
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
