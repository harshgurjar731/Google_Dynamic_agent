/**
 * The settled build prerequisites as a timeline card (`prerequisites` and `code_prerequisites`
 * events): how each item was settled, never a credential's value. `not_needed` items are hidden;
 * deferred databases are kept out of the vault list and get their own link to `/databases`.
 */
import { Link } from "@tanstack/react-router";
import {
  CheckCircle2,
  Clock,
  Code2,
  Database,
  KeyRound,
  MessageSquare,
  Plug,
  Server,
  SkipForward,
  type LucideIcon,
} from "lucide-react";

export interface PrerequisiteItemView {
  key: string;
  category: string;
  label?: string;
  name?: string;
  service?: string;
  status: string;
  auto?: boolean;
  secret_name?: string | null;
  instruction?: string;
  connector_name?: string;
  connection_name?: string;
  value?: string | null;
}

export interface PrerequisitesEvent {
  stage?: string;
  subject?: string;
  choice?: string;
  asked?: boolean;
  reasoning?: string;
  counts?: Record<string, number>;
  items?: PrerequisiteItemView[];
}

const SETTLED: Record<
  string,
  { icon: LucideIcon; tone: string; text: (i: PrerequisiteItemView) => string }
> = {
  vault: {
    icon: KeyRound,
    tone: "text-emerald-300",
    text: (i) => `from the vault${i.secret_name ? ` (${i.secret_name})` : ""}`,
  },
  environment: { icon: Server, tone: "text-emerald-300", text: () => "from the environment" },
  answered: {
    icon: MessageSquare,
    tone: "text-emerald-300",
    text: (i) => (i.value ? `answered: ${i.value}` : "answered"),
  },
  skipped: {
    icon: SkipForward,
    tone: "text-muted-foreground",
    text: (i) => `done without it${i.instruction ? ` — ${i.instruction}` : ""}`,
  },
  deferred: {
    icon: Clock,
    tone: "text-amber-300",
    text: (i) =>
      i.category === "database"
        ? `connect ${i.name || i.label} on the Databases page — queries report a configuration error until then`
        : `add ${i.name || i.label} to the vault — the workflow reports a configuration error until then`,
  },
  connector: {
    icon: Plug,
    tone: "text-sky-300",
    text: (i) =>
      `through the connector ${i.connector_name ?? ""}${i.auto ? " (already planned)" : ""}`,
  },
  code: { icon: Code2, tone: "text-violet-300", text: () => "built as code calling its API" },
  database: {
    icon: Database,
    tone: "text-sky-300",
    text: (i) =>
      `database connection ${i.connection_name ?? ""}${i.auto ? " (matched automatically)" : ""}`,
  },
  not_needed: { icon: CheckCircle2, tone: "text-muted-foreground", text: () => "not needed" },
  pending: { icon: Clock, tone: "text-amber-300", text: () => "waiting for an answer" },
};

export function PrerequisitesCard({ event }: { event: unknown }) {
  const ev = event as PrerequisitesEvent;
  const items = (ev.items ?? []).filter((i) => i.status !== "not_needed");
  const deferredDbs = items.filter((i) => i.status === "deferred" && i.category === "database");
  const rest = items.filter((i) => !(i.status === "deferred" && i.category === "database"));
  if (!items.length)
    return (
      <p className="text-xs text-muted-foreground">
        {ev.stage === "code" ? "The code needs nothing from you." : "Nothing needed from you."}
      </p>
    );
  return (
    <div className="space-y-2 text-xs">
      {ev.subject && <p className="text-muted-foreground">For {ev.subject}</p>}
      <ul className="space-y-1">
        {rest.map((i) => {
          const s = SETTLED[i.status] ?? SETTLED["pending"]!;
          const Icon = s.icon;
          return (
            <li key={i.key} className="flex items-start gap-2">
              <Icon className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${s.tone}`} />
              <span>
                <span className="font-medium">{i.label || i.name || i.key}</span>
                {i.service && <span className="text-muted-foreground"> · {i.service}</span>} —{" "}
                {s.text(i)}
              </span>
            </li>
          );
        })}
      </ul>
      {deferredDbs.length > 0 && (
        <Link to="/databases" className="inline-block text-primary hover:underline">
          Connect {deferredDbs.map((d) => d.name || d.label).join(", ")} →
        </Link>
      )}
      {ev.reasoning && <p className="text-muted-foreground italic">{ev.reasoning}</p>}
    </div>
  );
}
