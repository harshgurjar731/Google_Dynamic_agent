/**
 * The building blocks of the sign-in screens and access states: the brand panel, form parts,
 * the loading splash and the no-access page. `data-auth` attributes and the `auth-pending`
 * class drive the GSAP intro (lib/gsap.useAuthIntro).
 */
import { useMemo, useRef, useState, type InputHTMLAttributes, type ReactNode } from "react";
import { Link } from "@tanstack/react-router";
import { AlertCircle, Check, Eye, EyeOff, Loader2, Lock, Sparkles, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ThemeToggle } from "@/components/layout/ThemeToggle";
import { useAuthIntro } from "@/lib/gsap";
import { useUiConfig } from "@/lib/uiConfig";
import { cn } from "@/lib/utils";

export function BrandMark({ className }: { className?: string | undefined }) {
  return (
    <span
      className={cn(
        "inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-brand text-primary-foreground shadow-[0_0_24px_var(--glow)]",
        className,
      )}
    >
      <Sparkles className="h-[55%] w-[55%]" />
    </span>
  );
}

const USER_POINTS = [
  {
    title: "Design agents and workflows",
    body: "Describe a goal; the planner composes agents, tools and steps.",
  },
  {
    title: "Each workspace runs on its own Google credentials, data and traces.",
    body: "Nothing is shared between workspaces.",
  },
  {
    title: "Governed by roles and rules",
    body: "Permissions, safety rules and reviews on every run.",
  },
];

const ADMIN_POINTS = [
  { title: "Isolated workspaces", body: "Each team gets its own data, runs and traces." },
  { title: "Workspaces on Google credentials", body: "Workspaces on Google Cloud projects." },
  {
    title: "Users, roles and permissions",
    body: "Invite people and decide what each role can open.",
  },
  { title: "A full audit trail", body: "Every administrative change is recorded." },
];

export function AuthLayout({
  variant = "user",
  children,
}: {
  variant?: "user" | "admin";
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useAuthIntro(ref);
  const cfg = useUiConfig();
  const points = variant === "admin" ? ADMIN_POINTS : USER_POINTS;
  const heading =
    variant === "admin"
      ? "Run the platform."
      : `${cfg.UI_BRAND_TITLE} ${cfg.UI_BRAND_SUBTITLE}`.trim();
  return (
    <div
      ref={ref}
      className="auth-pending relative grid min-h-screen bg-background lg:grid-cols-[1.1fr_1fr]"
    >
      <aside className="relative hidden overflow-hidden border-r border-border bg-muted/20 p-12 lg:flex lg:flex-col">
        <div
          data-auth="glow"
          className="pointer-events-none absolute -top-24 -left-24 h-80 w-80 rounded-full bg-primary/20 blur-3xl"
        />
        <div
          data-auth="glow"
          className="pointer-events-none absolute right-0 bottom-0 h-72 w-72 rounded-full bg-primary/10 blur-3xl"
        />
        <div className="relative flex items-center gap-3">
          <BrandMark />
          <div className="leading-tight">
            <p className="font-display text-sm font-bold">{cfg.UI_BRAND_TITLE}</p>
            <p className="text-xs text-muted-foreground">
              {variant === "admin" ? "Admin console" : cfg.UI_BRAND_SUBTITLE}
            </p>
          </div>
        </div>
        <div className="relative mt-auto mb-auto max-w-md space-y-8">
          <h1
            data-auth="title"
            className="font-display text-4xl leading-tight font-bold tracking-tight"
          >
            {heading}
          </h1>
          <ul className="space-y-5">
            {points.map((p) => (
              <li key={p.title} data-auth="point" className="flex gap-3">
                <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-primary/40 bg-primary/10 text-primary">
                  <Check className="h-3.5 w-3.5" />
                </span>
                <div>
                  <p className="text-sm font-medium">{p.title}</p>
                  <p className="text-xs text-muted-foreground">{p.body}</p>
                </div>
              </li>
            ))}
          </ul>
        </div>
        {variant === "admin" && (
          <p className="relative text-xs text-muted-foreground">
            Add a workspace with its service-account key — it is verified before it is saved.
          </p>
        )}
      </aside>
      <main className="relative flex items-center justify-center p-6">
        <div className="absolute top-4 right-4">
          <ThemeToggle />
        </div>
        <div data-auth="form" className="w-full max-w-sm">
          {children}
        </div>
      </main>
    </div>
  );
}

export function FormHeader({ title, description }: { title: string; description?: ReactNode }) {
  return (
    <div className="mb-6 space-y-1.5" data-auth="field">
      <div className="mb-4 lg:hidden">
        <BrandMark />
      </div>
      <h2 className="font-display text-2xl font-bold tracking-tight">{title}</h2>
      {description && <p className="text-sm text-muted-foreground">{description}</p>}
    </div>
  );
}

export function FormError({ message }: { message?: string | null | undefined }) {
  if (!message) return null;
  return (
    <div
      role="alert"
      className="flex items-start gap-2 rounded-lg border border-red/30 bg-red/10 px-3 py-2 text-sm text-red"
    >
      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
      <span>{message}</span>
    </div>
  );
}

export function SubmitButton({
  pending,
  children,
  disabled,
}: {
  pending: boolean;
  children: ReactNode;
  disabled?: boolean | undefined;
}) {
  return (
    <Button type="submit" className="w-full" disabled={pending || disabled} data-auth="field">
      {pending && <Loader2 className="h-4 w-4 animate-spin" />}
      {children}
    </Button>
  );
}

type FieldProps = Omit<InputHTMLAttributes<HTMLInputElement>, "onChange" | "value"> & {
  label: string;
  value: string;
  onChange: (value: string) => void;
  hint?: ReactNode;
};

export function TextField({ label, value, onChange, hint, id, ...rest }: FieldProps) {
  const fid = id ?? `f-${label.toLowerCase().replace(/\W+/g, "-")}`;
  return (
    <div className="space-y-1.5" data-auth="field">
      <Label htmlFor={fid}>{label}</Label>
      <Input id={fid} value={value} onChange={(e) => onChange(e.target.value)} {...rest} />
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

export function passwordScore(pw: string): number {
  let s = 0;
  if (pw.length >= 8) s++;
  if (pw.length >= 12) s++;
  if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) s++;
  if (/\d/.test(pw)) s++;
  if (/[^A-Za-z0-9]/.test(pw)) s++;
  return Math.min(4, s);
}

const STRENGTH = [
  { label: "Too short", className: "bg-red" },
  { label: "Weak", className: "bg-red" },
  { label: "Fair", className: "bg-orange" },
  { label: "Good", className: "bg-yellow" },
  { label: "Strong", className: "bg-green" },
];

export function PasswordStrength({ password }: { password: string }) {
  const score = password.length < 8 ? 0 : passwordScore(password);
  const meta = STRENGTH[score]!;
  if (!password) return null;
  return (
    <div className="space-y-1">
      <div className="flex gap-1">
        {[1, 2, 3, 4].map((i) => (
          <span
            key={i}
            className={cn("h-1 flex-1 rounded-full", i <= score ? meta.className : "bg-muted")}
          />
        ))}
      </div>
      <p className="text-[11px] text-muted-foreground">{meta.label} · at least 8 characters</p>
    </div>
  );
}

export function PasswordField({
  label = "Password",
  value,
  onChange,
  showStrength = false,
  autoComplete = "current-password",
  id,
  ...rest
}: Omit<FieldProps, "label" | "type"> & { label?: string; showStrength?: boolean }) {
  const [shown, setShown] = useState(false);
  const fid = id ?? `f-${label.toLowerCase().replace(/\W+/g, "-")}`;
  return (
    <div className="space-y-1.5" data-auth="field">
      <Label htmlFor={fid}>{label}</Label>
      <div className="relative">
        <Lock className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          id={fid}
          type={shown ? "text" : "password"}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          autoComplete={autoComplete}
          className="pr-9 pl-8"
          {...rest}
        />
        <button
          type="button"
          onClick={() => setShown((s) => !s)}
          className="absolute top-1/2 right-2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
          aria-label={shown ? "Hide password" : "Show password"}
        >
          {shown ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
        </button>
      </div>
      {showStrength && <PasswordStrength password={value} />}
    </div>
  );
}

export function PasswordMatch({ password, confirm }: { password: string; confirm: string }) {
  const ok = useMemo(() => !!confirm && password === confirm, [password, confirm]);
  if (!confirm) return null;
  return (
    <p className={cn("flex items-center gap-1 text-[11px]", ok ? "text-green" : "text-red")}>
      {ok ? <Check className="h-3 w-3" /> : <X className="h-3 w-3" />}
      {ok ? "Passwords match" : "Passwords don't match"}
    </p>
  );
}

export function Splash({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-4 bg-background">
      <BrandMark className="h-11 w-11 animate-pulse" />
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="h-3.5 w-3.5 animate-spin" /> {label}
      </p>
    </div>
  );
}

export function NoAccess({
  workspace,
  role,
}: {
  workspace?: string | null | undefined;
  role?: string | null | undefined;
}) {
  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center gap-3 p-8 text-center">
      <span className="flex h-12 w-12 items-center justify-center rounded-full border border-border bg-muted/30">
        <Lock className="h-5 w-5 text-muted-foreground" />
      </span>
      <h2 className="font-display text-xl font-bold">You don't have access to this page</h2>
      <p className="max-w-md text-sm text-muted-foreground">
        {workspace ? (
          <>
            Your role
            {role ? (
              <>
                {" "}
                (<span className="text-foreground">{role}</span>)
              </>
            ) : null}{" "}
            in <span className="text-foreground">{workspace}</span> doesn't include this page.
          </>
        ) : (
          "Your role doesn't include this page."
        )}{" "}
        Ask a platform admin if you need it.
      </p>
      <Button asChild variant="outline" size="sm">
        <Link to="/">Go home</Link>
      </Button>
    </div>
  );
}
