/**
 * Every provider word the UI shows, in one place (08_google_cloud/09_ui_parity.md).
 * Product branding (UI_BRAND_TITLE) does not belong here.
 */
export const PROVIDER = {
  cloud: "Google Cloud",
  models: "Gemini",
  modelCatalog: "Vertex AI model catalog",
  workflows: "Temporal",
  worker: "workflow worker",
  workflowServer: "workflow server",
  observability: "Cloud Trace",
  console: "Google Cloud console",
  credential: "service-account key",
  credentialPlural: "Google credentials",
  account: "Google Cloud project",
  library: "RAG library",
  moderation: "Moderation",
} as const;

export type ProviderWord = keyof typeof PROVIDER;
