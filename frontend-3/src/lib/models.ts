/** Model pickers and defaults from the Settings page (`GET /api/settings/public`), with an offline fallback. */
import { useQuery } from "@tanstack/react-query";

import { QK } from "@/api/queryKeys";
import { settingsApi, type ModelChoice, type PublicCatalogModel } from "@/api/settings";

/** Used only before `/api/settings/public` loads. */
export const FALLBACK_DEFAULT = "gemini-2.5-pro";

/** Fallback list only; the real list comes from the server's `models.choices`. */
export const CHAT_MODELS: ModelChoice[] = [
  { value: "gemini-2.5-pro", label: "Gemini 2.5 Pro" },
  { value: "gemini-2.5-flash", label: "Gemini 2.5 Flash" },
  { value: "gemini-2.5-flash-lite", label: "Gemini 2.5 Flash-Lite" },
];

export interface ModelConfig {
  choices: ModelChoice[];
  defaultAgentModel: string;
  chatDefaultModel: string;
  orchestratorModel: string;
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
    allModels: models?.catalog ?? [],
    isLoaded: isSuccess,
  };
}

/** The display label for a model id, else the id itself. */
export function modelLabel(choices: ModelChoice[], value: string | null | undefined): string {
  if (!value) return "";
  const hit = choices.find((c) => c.value === value) ?? CHAT_MODELS.find((c) => c.value === value);
  return hit?.label ?? value;
}
