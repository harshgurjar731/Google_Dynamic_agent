/** Model pickers and defaults from the Settings page (`GET /api/settings/public`), with an offline fallback. */
import { useQuery } from "@tanstack/react-query";

import { QK } from "@/api/queryKeys";
import { settingsApi, type ModelChoice, type PublicCatalogModel } from "@/api/settings";

/** Used only before `/api/settings/public` loads (the backend's DEFAULT_AGENT_MODEL default). */
export const FALLBACK_DEFAULT = "gemini-4-argon";

/** Fallback list only (the backend's AGENT_MODEL_CHOICES default); the real list is the server's `models.choices`. */
export const CHAT_MODELS: ModelChoice[] = [
  { value: "gemini-4-argon", label: "Gemini 4 Argon" },
  { value: "gemini-3.8-flash", label: "Gemini 3.8 Flash" },
  { value: "gemini-3.5-flash-lite", label: "Gemini 3.5 Flash-Lite" },
  { value: "gemini-4-hydrogen", label: "Gemini 4 Hydrogen" },
  { value: "gemini-4-neon", label: "Gemini 4 Neon" },
  { value: "gemini-3.7-flash", label: "Gemini 3.7 Flash" },
];

/** Used only before `/api/settings/public` loads (the backend's MODERATION_MODEL default). */
export const FALLBACK_MODERATION_MODEL = "gemini-4-argon";

export interface ModelConfig {
  choices: ModelChoice[];
  defaultAgentModel: string;
  chatDefaultModel: string;
  orchestratorModel: string;
  moderationModel: string;
  allModels: PublicCatalogModel[];
  isLoaded: boolean;
}

export function useModelConfig(): ModelConfig {
  const { data, isSuccess } = useQuery({
    queryKey: QK.publicConfig(),
    queryFn: settingsApi.public,
    staleTime: 60_000,
  });
  const models = data?.models;
  const choices = models?.choices?.length ? models.choices : CHAT_MODELS;
  return {
    choices,
    defaultAgentModel: models?.default_agent_model || FALLBACK_DEFAULT,
    chatDefaultModel: models?.chat_default_model || FALLBACK_DEFAULT,
    orchestratorModel: models?.orchestrator_model || FALLBACK_DEFAULT,
    moderationModel: models?.moderation_model || FALLBACK_MODERATION_MODEL,
    allModels: models?.catalog ?? [],
    isLoaded: isSuccess,
  };
}

/** The display label for a model id: the configured choice, else the catalog name, else the id. */
export function modelLabel(
  choices: ModelChoice[],
  value: string | null | undefined,
  catalog: readonly PublicCatalogModel[] = [],
): string {
  if (!value) return "";
  const hit = choices.find((c) => c.value === value) ?? CHAT_MODELS.find((c) => c.value === value);
  if (hit) return hit.label;
  return catalog.find((m) => m.id === value || m.aliases.includes(value))?.name ?? value;
}
