/**
 * Words and numbers for a tracked request: what it is, how far it has got and what it is
 * doing now. All of it comes from what actually happened, never from a timer.
 */
import type { TrackedOp } from "@/stores/ops";

/** Path segment → verb. */
export const ACTIONS: Record<string, string> = {
  activate: "Activating",
  activation: "Updating activation",
  "agent-evaluate": "Evaluating agent",
  apply: "Applying revision",
  approve: "Approving",
  archive: "Archiving",
  "auth-url": "Opening sign-in",
  build: "Building",
  cancel: "Cancelling",
  check: "Running diagnostics",
  "check-all": "Checking servers",
  "check-key": "Checking key",
  classify: "Classifying",
  cleanup: "Cleaning up",
  commands: "Running command",
  commit: "Committing to the graph",
  completions: "Generating answer",
  decision: "Recording decision",
  decisions: "Answering",
  "delete-workflow": "Deleting workflow",
  "deploy-workflow": "Deploying workflow",
  disconnect: "Disconnecting",
  discard: "Discarding",
  distill: "Distilling knowledge",
  draft: "Drafting with AI",
  embed: "Embedding",
  ensure: "Preparing optimizer",
  execute: "Starting run",
  export: "Exporting",
  extend: "Extending",
  extract: "Extracting knowledge",
  "fix-fan-outs": "Fixing fan-outs",
  fix: "Fixing with AI",
  "generate-key": "Generating key",
  "health-check": "Checking health",
  import: "Importing",
  login: "Signing in",
  logout: "Signing out",
  missing: "Checking attributes",
  orchestrate: "Running agent",
  package: "Building package",
  plan: "Planning workflow",
  preview: "Previewing",
  propose: "Proposing",
  provision: "Provisioning",
  publish: "Publishing",
  "publish-mcp": "Publishing to MCP",
  reconnect: "Reconnecting",
  "rebuild-activity": "Rebuilding activity",
  rebuild: "Rebuilding",
  "recheck-key": "Re-checking key",
  redistill: "Re-distilling",
  refresh: "Refreshing",
  register: "Registering workflow",
  reject: "Rejecting",
  reset: "Resetting",
  restore: "Restoring",
  retrieve: "Retrieving knowledge",
  review: "Reviewing models",
  reveal: "Revealing",
  rollback: "Rolling back",
  "rotate-key": "Rotating key",
  "run-workflow": "Running workflow",
  search: "Searching",
  "send-tool": "Sending tool",
  signals: "Sending signal",
  suggest: "Suggesting rules",
  sync: "Syncing",
  "sync-taxonomy": "Syncing taxonomy",
  synthesis: "Starting synthesis",
  synthesize: "Synthesizing",
  terminate: "Terminating",
  test: "Testing",
  "turn-off": "Turning off",
  unarchive: "Restoring",
  undo: "Undoing",
  upload: "Uploading",
  validate: "Validating",
  webpage: "Importing webpage",
  "wire-arguments": "Wiring arguments",
  "workflow-plan": "Planning workflow",
  "workflow-refine": "Refining workflow",
  "workflow-verify": "Verifying workflow",
};

/** Resource names. */
export const NOUNS: Record<string, [singular: string, plural: string]> = {
  agents: ["agent", "agents"],
  annotations: ["annotation", "annotations"],
  categories: ["category", "categories"],
  concepts: ["concept", "concepts"],
  connectors: ["connector", "connectors"],
  conversations: ["conversation", "conversations"],
  credentials: ["credentials", "credentials"],
  databases: ["database", "databases"],
  deployments: ["deployment", "deployments"],
  documents: ["document", "documents"],
  executions: ["run", "runs"],
  items: ["item", "items"],
  libraries: ["library", "libraries"],
  queries: ["query", "queries"],
  "remote-servers": ["server", "servers"],
  revisions: ["revision", "revisions"],
  roles: ["role", "roles"],
  rules: ["rule", "rules"],
  runs: ["run", "runs"],
  "safety-rules": ["safety rule", "safety rules"],
  schemes: ["scheme", "schemes"],
  secrets: ["secret", "secrets"],
  servers: ["server", "servers"],
  settings: ["settings", "settings"],
  sources: ["source", "sources"],
  templates: ["template", "templates"],
  tools: ["tool", "tools"],
  users: ["user", "users"],
  versions: ["version", "versions"],
  workflows: ["workflow", "workflows"],
  workspaces: ["workspace", "workspaces"],
};

export function isId(segment: string): boolean {
  return /^\d+$/.test(segment) || /^[0-9a-f-]{12,}$/i.test(segment);
}

function cap(s: string): string {
  return s ? s[0]!.toUpperCase() + s.slice(1) : s;
}

/** A label for a request, from its method and URL. */
export function describeRequest(method: string, url: string): string {
  const m = method.toUpperCase();
  const path = (url.split("?")[0] ?? "").replace(/^\/api\/?/, "");
  const segs = path.split("/").filter(Boolean).map(decodeURIComponent);
  let noun: [string, string] | null = null;
  let hasId = false;
  for (const s of segs) {
    if (NOUNS[s]) {
      noun = NOUNS[s]!;
      hasId = false;
    } else if (noun && (isId(s) || !ACTIONS[s])) {
      hasId = true;
    }
  }
  const last = segs[segs.length - 1] ?? "";
  const verb = ACTIONS[last];
  if (verb && m !== "GET")
    return noun
      ? `${verb} ${hasId ? noun[0] : noun[1]}`.replace(/ settings settings$/, " settings")
      : verb;
  const thing = noun ? (hasId ? noun[0] : noun[1]) : segs[0]?.replace(/-/g, " ") || "data";
  switch (m) {
    case "GET":
      return `Loading ${thing}`;
    case "POST":
      return verb ?? `Creating ${noun ? noun[0] : thing}`;
    case "PUT":
    case "PATCH":
      return `Saving ${thing}`;
    case "DELETE":
      return `Deleting ${thing}`;
    default:
      return cap(thing);
  }
}

export function formatBytes(n: number | undefined | null): string {
  if (!n || n < 0) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

/** 0–1 when something measurable is known (bytes moving, or a counted stage); else null. */
export function opFraction(op: TrackedOp): number | null {
  const up = op.upload;
  if (up?.total && up.loaded < up.total) return up.loaded / up.total;
  if (op.measured && op.measured.total > 0)
    return Math.min(1, op.measured.done / op.measured.total);
  const down = op.download;
  if (down?.total) return Math.min(1, down.loaded / down.total);
  if (op.layers.length) {
    const done = op.layers.filter(
      (l) => l.state === "completed" || l.state === "skipped" || l.state === "failed",
    ).length;
    return done / op.layers.length;
  }
  return null;
}

/** "3 / 12 documents" style counters. */
export function opCount(op: TrackedOp): string | null {
  const up = op.upload;
  if (up?.total && up.loaded < up.total)
    return `${formatBytes(up.loaded)} / ${formatBytes(up.total)}`;
  if (op.measured && op.measured.total > 0) return `${op.measured.done} / ${op.measured.total}`;
  const done = op.layers.filter((l) => l.state === "completed" || l.state === "skipped").length;
  if (op.layers.length) return `${done} / ${op.layers.length}`;
  return null;
}

export const STEP_VERB: Record<string, string> = {
  model: "Calling model",
  tool: "Running tool",
  step: "Workflow step",
  stage: "",
};

export function activeStep(op: TrackedOp) {
  for (let i = op.steps.length - 1; i >= 0; i--)
    if (op.steps[i]!.state === "active") return op.steps[i]!;
  return null;
}

/** What it is doing now. */
export function opActivity(op: TrackedOp): string {
  if (op.status === "failed") return op.error || "Failed";
  if (op.status === "completed") return "Done";
  const up = op.upload;
  if (up?.total && up.loaded < up.total) return "Uploading";
  const step = activeStep(op);
  if (step) {
    const verb = STEP_VERB[step.kind];
    return verb ? `${verb}: ${step.name}` : step.name;
  }
  const layer = op.layers.find((l) => l.state === "active");
  if (layer) return layer.label;
  if (op.stage) return op.stage;
  return op.live ? "Working" : "Waiting for the server";
}

/** A secondary line: the latest note, or the last finished step. */
export function opDetail(op: TrackedOp): string | null {
  if (op.note) return op.note;
  const done = [...op.steps].reverse().find((s) => s.state !== "active");
  if (done)
    return `${done.name}${done.ms !== undefined ? ` · ${(done.ms / 1000).toFixed(1)}s` : ""}`;
  return null;
}
