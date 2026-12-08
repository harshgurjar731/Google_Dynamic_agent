/**
 * The landing page's content sections: Manifesto, Problem, Solution, Product reveal, Features,
 * Use cases, Integrations, Security and Personas, with an integration strip. Animated through
 * `data-a` attributes by `motion.ts`.
 *
 * Reconstructed copy: the original marketing text was not available verbatim; the headings and
 * items named in the description are kept word for word, and provider words follow
 * 08_google_cloud/09_ui_parity.md.
 */
import { useState, type ReactNode } from "react";
import {
  Activity,
  Bot,
  Eye,
  Fingerprint,
  GitBranch,
  KeyRound,
  Layers,
  Lock,
  Network,
  ScrollText,
  ShieldCheck,
  Sparkles,
  Workflow,
  Wrench,
} from "lucide-react";

import { cn } from "@/lib/utils";

import {
  ChatVisual,
  CodeVisual,
  DagVisual,
  GraphVisual,
  ReviewVisual,
  TraceVisual,
  WorkspacesVisual,
} from "./visuals";

function Section({
  id,
  eyebrow,
  title,
  intro,
  children,
  className,
}: {
  id: string;
  eyebrow: string;
  title: string;
  intro?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section id={id} className={cn("mx-auto max-w-6xl px-6 py-24", className)}>
      <p className="mb-3 font-mono text-xs tracking-widest text-primary uppercase" data-a="reveal">
        {eyebrow}
      </p>
      <h2
        className="max-w-3xl font-display text-3xl font-semibold tracking-tight md:text-5xl"
        data-a="heading"
      >
        {title}
      </h2>
      {intro && (
        <p className="mt-4 max-w-2xl text-muted-foreground" data-a="reveal">
          {intro}
        </p>
      )}
      <div className="mt-12">{children}</div>
    </section>
  );
}

export const INTEGRATIONS = [
  "Vertex AI Gemini",
  "Gemini Agents",
  "Temporal Workflows",
  "Cloud Trace",
  "Secret Manager",
  "Cloud SQL",
  "MCP servers",
  "Model Armor",
  "PostgreSQL",
  "Slack",
  "Jira",
  "GitHub",
];

export function IntegrationStrip() {
  const items = [...INTEGRATIONS, ...INTEGRATIONS];
  return (
    <div className="overflow-hidden border-y border-border py-5">
      <div className="flex w-max gap-10" data-a="marquee">
        {items.map((x, i) => (
          <span key={i} className="font-mono text-sm whitespace-nowrap text-muted-foreground">
            {x}
          </span>
        ))}
      </div>
    </div>
  );
}

const MANIFESTO =
  "Business processes deserve more than a chatbot. Describe the outcome, and the platform designs the agents, builds the tools they lack, composes the workflow and proves it works — every designed agent runs on Gemini, on Google Cloud, with every step traced.";

export function Manifesto() {
  return (
    <section className="mx-auto max-w-5xl px-6 py-32" data-a="manifesto">
      <p className="font-display text-2xl leading-snug font-medium md:text-4xl">
        {MANIFESTO.split(" ").map((w, i) => (
          <span key={i} className="manifesto-word">
            {w}{" "}
          </span>
        ))}
      </p>
    </section>
  );
}

export const PROBLEMS = [
  {
    icon: Wrench,
    title: "Agents stop where their tools stop",
    body: "An agent can only do what its tools allow. When a tool is missing, the project stalls on a ticket.",
  },
  {
    icon: Layers,
    title: "Every process is a custom project",
    body: "Each new process means new prompts, new glue code and a new deployment — rebuilt from scratch every time.",
  },
  {
    icon: ShieldCheck,
    title: "Automation without guardrails",
    body: "Without rules, reviews and moderation, nobody will let an agent touch money, contracts or customers.",
  },
  {
    icon: Eye,
    title: "A black box nobody can audit",
    body: "When something goes wrong, there is no trace of which model said what, which tool ran, or who approved it.",
  },
];

export function Problem() {
  return (
    <Section id="problem" eyebrow="The problem" title="Why agent projects stall">
      <div className="grid gap-4 md:grid-cols-2" data-a="cards">
        {PROBLEMS.map((p) => (
          <div key={p.title} className="rounded-xl border border-border bg-card/60 p-6">
            <p.icon className="mb-3 h-5 w-5 text-primary" />
            <h3 className="font-semibold">{p.title}</h3>
            <p className="mt-2 text-sm text-muted-foreground">{p.body}</p>
          </div>
        ))}
      </div>
    </Section>
  );
}

export const STEPS = [
  {
    n: "01",
    title: "Describe the outcome",
    body: "Say what the process should achieve, in plain words. Attach documents and rules if you have them.",
  },
  {
    n: "02",
    title: "The platform designs it",
    body: "It classifies the domain, designs the agents and composes a workflow — running on the local engine or Temporal.",
  },
  {
    n: "03",
    title: "It equips itself",
    body: "Missing tools are synthesised, tested and registered; the workflow is dry-run against scenarios before publishing to Temporal.",
  },
];

export function Solution() {
  return (
    <Section id="solution" eyebrow="The solution" title="From a goal to a running workflow">
      <div className="grid gap-6 md:grid-cols-3">
        {STEPS.map((s) => (
          <div
            key={s.n}
            data-a="solution-step"
            className="rounded-xl border border-border bg-card/60 p-6"
          >
            <p className="font-mono text-sm text-primary">{s.n}</p>
            <h3 className="mt-2 text-lg font-semibold">{s.title}</h3>
            <p className="mt-2 text-sm text-muted-foreground">{s.body}</p>
          </div>
        ))}
      </div>
    </Section>
  );
}

export function PlatformMock() {
  return (
    <div
      className="grid gap-3 rounded-2xl border border-border bg-background/60 p-3 md:grid-cols-[180px_1fr]"
      data-a="tilt"
    >
      <div className="hidden space-y-1 rounded-lg bg-card/60 p-3 text-xs md:block">
        {["Chat", "Workflows", "Agents", "Tools", "Rules", "Logs"].map((x, i) => (
          <p
            key={x}
            className={cn(
              "rounded px-2 py-1",
              i === 1 ? "bg-primary/15 text-primary" : "text-muted-foreground",
            )}
          >
            {x}
          </p>
        ))}
      </div>
      <div className="rounded-lg bg-card/60 p-4">
        <DagVisual />
      </div>
    </div>
  );
}

const CAPTIONS = [
  {
    title: "Design",
    body: "A planner turns the goal into agents, tools and a workflow you can read.",
  },
  { title: "Refine", body: "Ask for changes in plain words; every proposal is a reviewable diff." },
  { title: "Run", body: "Publish to Temporal and watch every step traced to Cloud Trace." },
];

export function ProductReveal() {
  return (
    <section id="product" className="mx-auto max-w-6xl px-6 py-24" data-a="product">
      <div className="grid items-center gap-10 lg:grid-cols-[1fr_1.4fr]">
        <div className="space-y-8">
          {CAPTIONS.map((c, i) => (
            <div
              key={c.title}
              data-a="product-caption"
              className={cn(i > 0 && "product-caption-alt")}
            >
              <h3 className="font-display text-2xl font-semibold">{c.title}</h3>
              <p className="mt-2 text-muted-foreground">{c.body}</p>
            </div>
          ))}
        </div>
        <div data-a="iris">
          <PlatformMock />
        </div>
      </div>
    </section>
  );
}

export function Bento() {
  const tiles: Array<{
    icon: typeof Bot;
    title: string;
    body: string;
    visual?: ReactNode;
    span?: string;
  }> = [
    {
      icon: Wrench,
      title: "Self-equipping",
      body: "Tools synthesised, sandbox-tested and registered on demand.",
      visual: <CodeVisual />,
      span: "md:col-span-2",
    },
    {
      icon: Network,
      title: "Domain knowledge",
      body: "An ontology and industry knowledge steer every design.",
      visual: <GraphVisual />,
    },
    {
      icon: Activity,
      title: "Observable",
      body: "Every model call, tool and rule traced to Cloud Trace.",
      visual: <TraceVisual />,
      span: "md:col-span-2",
    },
    {
      icon: Fingerprint,
      title: "Human review",
      body: "Approvals with timeouts and escalation, where it matters.",
      visual: <ReviewVisual />,
    },
  ];
  return (
    <Section id="features" eyebrow="Features" title="Everything a production agent needs">
      <div className="grid gap-4 md:grid-cols-3" data-a="bento">
        {tiles.map((t) => (
          <div
            key={t.title}
            className={cn(
              "spotlight flex flex-col gap-3 rounded-xl border border-border bg-card/60 p-5",
              t.span,
            )}
            data-a="tilt"
          >
            <t.icon className="h-5 w-5 text-primary" />
            <div>
              <h3 className="font-semibold">{t.title}</h3>
              <p className="text-sm text-muted-foreground">{t.body}</p>
            </div>
            {t.visual}
          </div>
        ))}
      </div>
    </Section>
  );
}

export const USE_CASES = [
  {
    tab: "Finance",
    goal: "Approve invoices that match their purchase order; route the rest to a reviewer.",
    chips: ["extract", "match PO", "approval limit", "review", "post"],
    results: ["−70% manual checks", "Full audit trail"],
  },
  {
    tab: "Operations",
    goal: "Triage incoming incidents, enrich them and page the right on-call.",
    chips: ["classify", "enrich", "dedupe", "page"],
    results: ["Minutes to triage", "No missed pages"],
  },
  {
    tab: "Legal",
    goal: "Review supplier contracts against our playbook and flag deviations.",
    chips: ["parse", "compare clauses", "flag", "summarise"],
    results: ["Consistent reviews", "Explained flags"],
  },
  {
    tab: "Support",
    goal: "Answer tier-1 tickets from the knowledge base and escalate the rest.",
    chips: ["retrieve", "draft", "moderate", "escalate"],
    results: ["Faster replies", "Guardrailed answers"],
  },
];

export function UseCases() {
  const [i, setI] = useState(0);
  const uc = USE_CASES[i]!;
  return (
    <Section
      id="use-cases"
      eyebrow="Use cases"
      title="Built for the processes your teams already run"
    >
      <div className="relative mb-6 inline-flex rounded-full border border-border p-1">
        <span
          className="absolute top-1 bottom-1 rounded-full bg-primary/20 transition-all duration-300"
          style={{
            left: `calc(${(i / USE_CASES.length) * 100}% + 4px)`,
            width: `calc(${100 / USE_CASES.length}% - 8px)`,
          }}
        />
        {USE_CASES.map((u, k) => (
          <button
            key={u.tab}
            type="button"
            onClick={() => setI(k)}
            className={cn(
              "relative z-10 w-28 rounded-full py-1.5 text-sm",
              k === i ? "text-foreground" : "text-muted-foreground",
            )}
          >
            {u.tab}
          </button>
        ))}
      </div>
      <div
        key={uc.tab}
        className="grid gap-6 rounded-xl border border-border bg-card/60 p-6 md:grid-cols-3"
      >
        <div className="animate-in fade-in slide-in-from-bottom-2 duration-500">
          <p className="text-xs text-muted-foreground uppercase">Goal</p>
          <p className="mt-1">{uc.goal}</p>
        </div>
        <div className="animate-in fade-in slide-in-from-bottom-2 flex flex-wrap content-start gap-2 delay-150 duration-500 fill-mode-both">
          {uc.chips.map((c) => (
            <span
              key={c}
              className="flex items-center gap-1 rounded-full border border-border px-2.5 py-1 font-mono text-xs"
            >
              <Workflow className="h-3 w-3 text-primary" /> {c}
            </span>
          ))}
        </div>
        <div className="animate-in fade-in slide-in-from-bottom-2 space-y-2 delay-300 duration-500 fill-mode-both">
          {uc.results.map((r) => (
            <p key={r} className="flex items-center gap-2 text-sm">
              <Sparkles className="h-4 w-4 text-primary" /> {r}
            </p>
          ))}
        </div>
      </div>
    </Section>
  );
}

export function Integrations() {
  return (
    <Section
      id="integrations"
      eyebrow="Integrations"
      title="Built natively on Google Cloud"
      intro="Vertex AI Gemini for every model call, Temporal Workflows for durable execution, Cloud Trace for every step, and MCP connectors for the rest of your stack."
    >
      <div className="grid gap-6 md:grid-cols-2">
        <div data-a="side-card" data-side="left">
          <ChatVisual />
        </div>
        <div className="grid grid-cols-2 gap-3" data-a="cards">
          {INTEGRATIONS.slice(0, 8).map((x) => (
            <div key={x} className="rounded-lg border border-border bg-card/60 px-3 py-2 text-sm">
              {x}
            </div>
          ))}
        </div>
      </div>
    </Section>
  );
}

const SECURITY = [
  {
    icon: KeyRound,
    title: "Each team on its own Google credentials",
    body: "Every workspace runs on its own Google credentials, data and traces.",
  },
  {
    icon: Lock,
    title: "Secrets in a vault",
    body: "Tool credentials are stored encrypted and never shown again.",
  },
  {
    icon: ScrollText,
    title: "Rules you can read",
    body: "Business rules are checked and their verdicts traced to Cloud Trace.",
  },
  {
    icon: GitBranch,
    title: "Every change reviewable",
    body: "Workflow changes are versioned proposals you can diff, apply and undo.",
  },
];

export function Security() {
  return (
    <Section id="security" eyebrow="Security" title="Access you can explain">
      <div className="grid gap-6 lg:grid-cols-[1.3fr_1fr]">
        <div className="grid gap-4 sm:grid-cols-2" data-a="cards">
          {SECURITY.map((s) => (
            <div key={s.title} className="rounded-xl border border-border bg-card/60 p-5">
              <s.icon className="mb-2 h-5 w-5 text-primary" />
              <h3 className="font-semibold">{s.title}</h3>
              <p className="mt-1 text-sm text-muted-foreground">{s.body}</p>
            </div>
          ))}
        </div>
        <div data-a="side-card" data-side="right">
          <WorkspacesVisual />
        </div>
      </div>
    </Section>
  );
}

export const PERSONAS = [
  {
    role: "Process owners",
    body: "Describe the outcome and review what was built — no code required.",
  },
  {
    role: "Engineers",
    body: "Inspect the generated code, refine tools and deploy the worker package.",
  },
  { role: "Risk & compliance", body: "Set the rules and reviews, and audit every run end to end." },
];

export function Personas() {
  return (
    <Section id="personas" eyebrow="For every team" title="One platform, three ways in">
      <div className="grid gap-4 md:grid-cols-3">
        {PERSONAS.map((p) => (
          <div
            key={p.role}
            data-a="stack-item"
            className="rounded-xl border border-border bg-card/60 p-6"
          >
            <h3 className="font-semibold">{p.role}</h3>
            <p className="mt-2 text-sm text-muted-foreground">{p.body}</p>
          </div>
        ))}
      </div>
    </Section>
  );
}
