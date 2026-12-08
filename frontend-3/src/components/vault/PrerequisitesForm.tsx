/**
 * Answers a build's prerequisites question (`decision_required`, kind "prerequisites"), asked before
 * anything is built, or before one tool's code is generated (stage "code").
 *
 * - A typed credential goes to `POST /vault/secrets` first; the answer carries only the new entry's
 *   id. Values never travel in run answers.
 * - An MCP server or database made from the dialog is created first, so the answer names only its id.
 * - Linked credentials (items whose `integration` is an integration in this question) show inside
 *   their integration's card, and only when "Build it as code" is chosen; their answers are sent
 *   only then, and they do not count as open otherwise.
 */
import { useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  Code2,
  Database,
  KeyRound,
  Loader2,
  Plug,
  Plus,
  SkipForward,
  Clock,
} from "lucide-react";
import { toast } from "sonner";

import { connectorsApi } from "@/api";
import { errorMessage } from "@/api/client";
import { databasesApi } from "@/api/databases";
import { runsApi, type PrerequisiteAnswer } from "@/api/runs";
import { vaultApi } from "@/api/vault";
import { RegisterMcpConnectorDialog } from "@/components/connectors/RegisterMcpConnectorDialog";
import { DatabaseConnectionDialog } from "@/components/databases/DatabaseConnectionDialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { PendingQuestion } from "@/lib/runs/questionHosts";
import { cn } from "@/lib/utils";

import { VaultSecretDialog } from "./VaultSecretDialog";

interface Item {
  key: string;
  category: string;
  label: string;
  service: string;
  why: string;
  name: string;
  secret_kind?: string;
  sensitive?: boolean;
  required?: boolean;
  format_hint?: string;
  alternative?: string;
  default?: string;
  candidates: Array<{ id: string; name: string; label?: string | null; hint?: string | null }>;
  status: string;
  auto?: boolean;
  secret_id?: string | null;
  secret_name?: string | null;
  value?: string | null;
  instruction?: string;
  integration?: string;
  connectors: Array<{
    id: string;
    name: string;
    title?: string;
    is_directory?: boolean;
    is_authenticated?: boolean;
  }>;
  operations: string[];
  connector_id?: string;
  connector_name?: string;
  engine?: string;
  tables: string[];
  access?: string;
  connections: Array<{
    id: string;
    name: string;
    label?: string;
    engine?: string;
    database?: string;
    access?: string;
    status?: string;
  }>;
  connection_id?: string;
  connection_name?: string;
}

type Choice =
  | { action: "vault"; secret_id: string; secret_name: string }
  | { action: "environment" }
  | { action: "text"; text: string }
  | { action: "skip"; instruction: string }
  | { action: "defer" }
  | { action: "connector"; connector_id: string; connector_name: string }
  | { action: "code" }
  | { action: "database"; connection_id: string; connection_name: string };

export const CATEGORY_LABEL: Record<string, string> = {
  credential: "Credential",
  endpoint: "URL",
  configuration: "Setting",
  information: "Information",
  integration: "Integration",
  database: "Database",
};

/** Credentials, URLs and settings go to the vault; information, integrations and databases do not. */
export function inVault(item: Pick<Item, "category">): boolean {
  return ["credential", "endpoint", "configuration"].includes(item.category);
}

/** Restores a settled status as a choice, else an information default. */
export function initialChoice(item: Item): Choice | null {
  switch (item.status) {
    case "connector":
      return item.connector_id
        ? {
            action: "connector",
            connector_id: item.connector_id,
            connector_name: item.connector_name ?? "",
          }
        : null;
    case "code":
      return { action: "code" };
    case "database":
      return item.connection_id
        ? {
            action: "database",
            connection_id: item.connection_id,
            connection_name: item.connection_name ?? "",
          }
        : null;
    case "vault":
      return item.secret_id
        ? { action: "vault", secret_id: item.secret_id, secret_name: item.secret_name ?? "" }
        : null;
    case "environment":
      return { action: "environment" };
  }
  if (item.category === "information" && item.default)
    return { action: "text", text: item.default };
  return null;
}

function Option({
  active,
  onClick,
  icon: Icon,
  label,
  detail,
  disabled,
}: {
  active: boolean;
  onClick: () => void;
  icon: typeof Plug;
  label: string;
  detail?: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "flex items-start gap-2 rounded-lg border p-2 text-left text-xs disabled:opacity-40",
        active ? "border-primary bg-primary/10" : "border-border hover:border-primary/40",
      )}
    >
      <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
      <span>
        <span className="block text-sm">{label}</span>
        {detail && <span className="block text-muted-foreground">{detail}</span>}
      </span>
    </button>
  );
}

function ItemHeader({ item, icon: Icon }: { item: Item; icon: typeof Plug }) {
  return (
    <div className="mb-2">
      <p className="flex items-center gap-1.5 text-sm font-medium">
        <Icon className="h-4 w-4 text-primary" /> {item.label || item.name}
        <span className="rounded border border-border px-1 text-[10px] font-normal text-muted-foreground">
          {CATEGORY_LABEL[item.category] ?? item.category}
        </span>
        {item.service && (
          <span className="text-xs font-normal text-muted-foreground">{item.service}</span>
        )}
      </p>
      {item.why && <p className="text-xs text-muted-foreground">{item.why}</p>}
    </div>
  );
}

function SkipInstruction({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
}) {
  return (
    <Textarea
      value={value}
      onChange={(e) => onChange(e.target.value)}
      rows={2}
      placeholder={placeholder}
      className="mt-2 text-xs"
    />
  );
}

function ItemCard({
  item,
  choice,
  setChoice,
  vaultOn,
}: {
  item: Item;
  choice: Choice | null;
  setChoice: (c: Choice | null) => void;
  vaultOn: boolean;
}) {
  const [adding, setAdding] = useState(false);
  if (item.category === "information")
    return (
      <div className="rounded-lg border border-border p-3">
        <ItemHeader item={item} icon={KeyRound} />
        <Input
          value={choice?.action === "text" ? choice.text : ""}
          onChange={(e) => setChoice({ action: "text", text: e.target.value })}
          placeholder={item.format_hint || "Your answer"}
        />
        <button
          type="button"
          className="mt-1 text-xs text-muted-foreground underline"
          onClick={() => setChoice({ action: "skip", instruction: "" })}
        >
          Let the build assume
        </button>
        {choice?.action === "skip" && (
          <p className="text-[11px] text-muted-foreground">
            The build will assume {item.default || "a sensible value"}.
          </p>
        )}
      </div>
    );
  return (
    <div className="rounded-lg border border-border p-3">
      <ItemHeader item={item} icon={KeyRound} />
      <div className="grid gap-2 sm:grid-cols-2">
        {item.candidates.slice(0, 3).map((c) => (
          <Option
            key={c.id}
            icon={KeyRound}
            active={choice?.action === "vault" && choice.secret_id === c.id}
            onClick={() => setChoice({ action: "vault", secret_id: c.id, secret_name: c.name })}
            label={`Use ${c.label || c.name}`}
            detail={[c.name, c.hint].filter(Boolean).join(" · ")}
          />
        ))}
        <Option
          icon={Plus}
          active={false}
          disabled={!vaultOn}
          onClick={() => setAdding(true)}
          label="Enter it now"
          detail="Stored in the vault first, then used"
        />
        <Option
          icon={Clock}
          active={choice?.action === "defer"}
          onClick={() => setChoice({ action: "defer" })}
          label="Add it later"
          detail={`The workflow reports a configuration error until ${item.name} is in the vault`}
        />
        <Option
          icon={SkipForward}
          active={choice?.action === "skip"}
          onClick={() => setChoice({ action: "skip", instruction: "" })}
          label={`Proceed without ${item.service || "it"}`}
          detail={item.alternative || "Say what to do instead"}
        />
      </div>
      {choice?.action === "vault" && !item.candidates.some((c) => c.id === choice.secret_id) && (
        <p className="mt-2 text-xs text-emerald-300">Saved to the vault as {choice.secret_name}.</p>
      )}
      {choice?.action === "skip" && (
        <SkipInstruction
          value={choice.instruction}
          onChange={(v) => setChoice({ action: "skip", instruction: v })}
          placeholder="What to do instead"
        />
      )}
      <VaultSecretDialog
        open={adding}
        onOpenChange={setAdding}
        preset={{
          name: item.name,
          label: item.label,
          kind: item.secret_kind || "api_key",
          service: item.service,
          description: item.why,
          sensitive: item.sensitive ?? true,
          origin: "build",
        }}
        onSaved={(s) => setChoice({ action: "vault", secret_id: s.id, secret_name: s.name })}
      />
    </div>
  );
}

function IntegrationCard({
  item,
  choice,
  setChoice,
  linked,
  renderLinked,
}: {
  item: Item;
  choice: Choice | null;
  setChoice: (c: Choice | null) => void;
  linked: Item[];
  renderLinked: (i: Item) => ReactNode;
}) {
  const [registering, setRegistering] = useState(false);
  const connectors = useQuery({ queryKey: ["connectors"], queryFn: () => connectorsApi.list() });
  const others = (connectors.data ?? []).filter(
    (c) =>
      c.active !== false &&
      c.id !== "document_library" &&
      !item.connectors.some((x) => x.id === c.id),
  );
  const picked =
    choice?.action === "connector"
      ? [...item.connectors, ...(connectors.data ?? [])].find((c) => c.id === choice.connector_id)
      : null;
  const notSignedIn =
    picked && (picked as { is_authenticated?: boolean }).is_authenticated === false;
  return (
    <div className="rounded-lg border border-border p-3">
      <ItemHeader item={item} icon={Plug} />
      {item.operations.length > 0 && (
        <p className="mb-2 text-xs">It will: {item.operations.join(", ")}</p>
      )}
      {item.status === "connector" && item.auto && (
        <p className="mb-2 text-xs text-sky-300">
          Already planned through the connector {item.connector_name}.
        </p>
      )}
      <div className="grid gap-2 sm:grid-cols-2">
        {item.connectors.slice(0, 3).map((c) => (
          <Option
            key={c.id}
            icon={Plug}
            active={choice?.action === "connector" && choice.connector_id === c.id}
            onClick={() =>
              setChoice({ action: "connector", connector_id: c.id, connector_name: c.name })
            }
            label={`Use ${c.title || c.name}`}
            detail={`${c.is_directory ? "Directory connector" : "Connector / MCP server"}${c.is_authenticated === false ? " · not signed in yet" : ""}`}
          />
        ))}
        <Option
          icon={Plus}
          active={false}
          onClick={() => setRegistering(true)}
          label="Register an MCP server"
          detail="Give its URL — it becomes a connector"
        />
        <Option
          icon={Code2}
          active={choice?.action === "code"}
          onClick={() => setChoice({ action: "code" })}
          label="Build it as code"
          detail={`An activity or tool calls ${item.service || "the service"}'s API — ${linked.length} credential(s) asked below`}
        />
        <Option
          icon={SkipForward}
          active={choice?.action === "skip"}
          onClick={() => setChoice({ action: "skip", instruction: "" })}
          label={`Proceed without ${item.service || "it"}`}
          detail="Do that part another way"
        />
      </div>
      <select
        className="mt-2 h-8 w-full rounded-md border border-input bg-background px-2 text-xs"
        value={
          choice?.action === "connector" &&
          !item.connectors.some((c) => c.id === choice.connector_id)
            ? choice.connector_id
            : ""
        }
        onChange={(e) => {
          const c = others.find((x) => x.id === e.target.value);
          if (c) setChoice({ action: "connector", connector_id: c.id, connector_name: c.name });
        }}
      >
        <option value="">…or use another connector</option>
        {others.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name}
          </option>
        ))}
      </select>
      {notSignedIn && (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-amber-300">
          <AlertTriangle className="h-3.5 w-3.5" /> This connector is not signed in yet — authorise
          it on the Connectors page before the workflow runs.
        </p>
      )}
      {choice?.action === "skip" && (
        <SkipInstruction
          value={choice.instruction}
          onChange={(v) => setChoice({ action: "skip", instruction: v })}
          placeholder="How to do that part instead"
        />
      )}
      {choice?.action === "code" && linked.length > 0 && (
        <div className="mt-3 space-y-2 border-t border-border pt-2">
          <p className="text-xs font-medium">
            What the code needs to call {item.service || "the service"}
          </p>
          {linked.map(renderLinked)}
        </div>
      )}
      <RegisterMcpConnectorDialog
        open={registering}
        onOpenChange={setRegistering}
        service={item.service}
        operations={item.operations}
        onSaved={(c) =>
          setChoice({ action: "connector", connector_id: c.id, connector_name: c.name })
        }
      />
    </div>
  );
}

function DatabaseCard({
  item,
  choice,
  setChoice,
  vaultOn,
  runId,
}: {
  item: Item;
  choice: Choice | null;
  setChoice: (c: Choice | null) => void;
  vaultOn: boolean;
  runId: string;
}) {
  const [connecting, setConnecting] = useState(false);
  const overview = useQuery({ queryKey: ["databases"], queryFn: databasesApi.overview });
  const all = overview.data?.connections ?? [];
  const others = all.filter((c) => !item.connections.some((x) => x.id === c.id));
  const picked =
    choice?.action === "database"
      ? ([...item.connections, ...all] as Array<{ id: string; access?: string }>).find(
          (c) => c.id === choice.connection_id,
        )
      : null;
  const tooWeak = item.access === "read_write" && picked && picked.access !== "read_write";
  return (
    <div className="rounded-lg border border-border p-3">
      <ItemHeader item={item} icon={Database} />
      <p className="mb-2 text-xs">
        The work must {item.access === "read_write" ? "read and write" : "read"} it
        {item.tables.length ? ` — tables: ${item.tables.join(", ")}` : ""}
        {item.engine ? ` · ${item.engine}` : ""}.
      </p>
      <div className="grid gap-2 sm:grid-cols-2">
        {item.connections.slice(0, 3).map((c) => (
          <Option
            key={c.id}
            icon={Database}
            active={choice?.action === "database" && choice.connection_id === c.id}
            onClick={() =>
              setChoice({ action: "database", connection_id: c.id, connection_name: c.name })
            }
            label={`Use ${c.name}`}
            detail={[
              c.label,
              c.engine,
              c.database,
              c.access === "read_write" ? "read-write" : "read-only",
              c.status && c.status !== "ok" ? c.status : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          />
        ))}
        <Option
          icon={Plus}
          active={false}
          disabled={!vaultOn}
          onClick={() => setConnecting(true)}
          label="Connect a database"
          detail="Host, database, user, password — tested first"
        />
        <Option
          icon={Clock}
          active={choice?.action === "defer"}
          onClick={() => setChoice({ action: "defer" })}
          label="Connect it later"
          detail={`Build now; queries report a configuration error until ${item.name} is connected`}
        />
        <Option
          icon={SkipForward}
          active={choice?.action === "skip"}
          onClick={() => setChoice({ action: "skip", instruction: "" })}
          label="Proceed without it"
          detail="e.g. the data comes in the run input"
        />
      </div>
      <select
        className="mt-2 h-8 w-full rounded-md border border-input bg-background px-2 text-xs"
        value={
          choice?.action === "database" && others.some((c) => c.id === choice.connection_id)
            ? choice.connection_id
            : ""
        }
        onChange={(e) => {
          const c = others.find((x) => x.id === e.target.value);
          if (c) setChoice({ action: "database", connection_id: c.id, connection_name: c.name });
        }}
      >
        <option value="">…or use another connection</option>
        {others.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name} · {c.engine_label}
          </option>
        ))}
      </select>
      {tooWeak && (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-amber-300">
          <AlertTriangle className="h-3.5 w-3.5" /> The work writes to this database, but the
          connection is read-only.
        </p>
      )}
      {choice?.action === "skip" && (
        <SkipInstruction
          value={choice.instruction}
          onChange={(v) => setChoice({ action: "skip", instruction: v })}
          placeholder="Where the data comes from instead"
        />
      )}
      <DatabaseConnectionDialog
        open={connecting}
        onOpenChange={setConnecting}
        preset={{
          name: item.name,
          label: item.label,
          description: item.why,
          ...(item.engine ? { engine: item.engine as never } : {}),
          ...(item.access ? { access: item.access as never } : {}),
          tables: item.tables,
          origin: "build",
          originRef: runId,
        }}
        onSaved={(c) =>
          setChoice({ action: "database", connection_id: c.id, connection_name: c.name })
        }
      />
    </div>
  );
}

function toAnswer(key: string, c: Choice): PrerequisiteAnswer | null {
  switch (c.action) {
    case "vault":
      return { key, action: "vault", secret_id: c.secret_id };
    case "text":
      return { key, action: "text", text: c.text };
    case "skip":
      return {
        key,
        action: "skip",
        ...(c.instruction.trim() ? { instruction: c.instruction.trim() } : {}),
      };
    case "defer":
      return { key, action: "defer" };
    case "connector":
      return { key, action: "connector", connector_id: c.connector_id };
    case "code":
      return { key, action: "code" };
    case "database":
      return { key, action: "database", connection_id: c.connection_id };
    default:
      return null;
  }
}

export function PrerequisitesForm({
  runId,
  question,
  onDone,
}: {
  runId: string;
  question: PendingQuestion;
  onDone?: (() => void) | undefined;
}) {
  const data = question.data as {
    title?: string;
    stage?: string;
    subject?: string;
    items?: Item[];
    problems?: string[];
    vault?: { enabled?: boolean };
  };
  const items = useMemo(
    () => (data.items ?? []).filter((i) => i.status !== "not_needed"),
    [data.items],
  );
  const vault = useQuery({ queryKey: ["vault"], queryFn: vaultApi.overview });
  const vaultOn = data.vault?.enabled ?? vault.data?.enabled ?? true;
  const integrationKeys = new Set(
    items.filter((i) => i.category === "integration").map((i) => i.key),
  );
  const isLinked = (i: Item) => !!i.integration && integrationKeys.has(i.integration);
  const [choices, setChoices] = useState<Record<string, Choice | null>>(() =>
    Object.fromEntries(items.map((i) => [i.key, initialChoice(i)])),
  );
  const [busy, setBusy] = useState(false);
  const set = (key: string) => (c: Choice | null) => setChoices((p) => ({ ...p, [key]: c }));

  const counted = items.filter((i) => {
    if (!isLinked(i)) return true;
    return choices[i.integration!]?.action === "code";
  });
  const open = counted.filter((i) => {
    const c = choices[i.key];
    if (!c) return i.required !== false;
    if (c.action === "text") return !c.text.trim();
    return false;
  });

  const send = async (choice: "continue" | "cancel") => {
    setBusy(true);
    try {
      const answers =
        choice === "cancel"
          ? []
          : counted.flatMap((i) => {
              const c = choices[i.key];
              const a = c ? toAnswer(i.key, c) : null;
              return a ? [a] : [];
            });
      await runsApi.decide(runId, question.id, choice, { answers });
      onDone?.();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const render = (i: Item) => {
    if (i.category === "integration")
      return (
        <IntegrationCard
          key={i.key}
          item={i}
          choice={choices[i.key] ?? null}
          setChoice={set(i.key)}
          linked={items.filter((x) => x.integration === i.key && x.key !== i.key)}
          renderLinked={(x) => (
            <ItemCard
              key={x.key}
              item={x}
              choice={choices[x.key] ?? null}
              setChoice={set(x.key)}
              vaultOn={vaultOn}
            />
          )}
        />
      );
    if (i.category === "database")
      return (
        <DatabaseCard
          key={i.key}
          item={i}
          choice={choices[i.key] ?? null}
          setChoice={set(i.key)}
          vaultOn={vaultOn}
          runId={runId}
        />
      );
    return (
      <ItemCard
        key={i.key}
        item={i}
        choice={choices[i.key] ?? null}
        setChoice={set(i.key)}
        vaultOn={vaultOn}
      />
    );
  };

  return (
    <div className="space-y-3">
      <div>
        <p className="text-sm font-medium">
          {data.title ??
            (data.stage === "code" ? "Before the code is generated" : "Before anything is built")}
        </p>
        {data.subject && <p className="text-xs text-muted-foreground">For {data.subject}</p>}
      </div>
      {(data.problems ?? []).map((p, i) => (
        <p key={i} className="flex items-start gap-1.5 text-xs text-amber-300">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" /> {p}
        </p>
      ))}
      {items.filter((i) => !isLinked(i)).map(render)}
      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={() => void send("continue")} disabled={busy || open.length > 0}>
          {busy && <Loader2 className="animate-spin" />} Continue the build
        </Button>
        <Button variant="ghost" onClick={() => void send("cancel")} disabled={busy}>
          Stop the build
        </Button>
        {open.length > 0 && (
          <span className="text-xs text-muted-foreground">{open.length} still open</span>
        )}
      </div>
    </div>
  );
}
