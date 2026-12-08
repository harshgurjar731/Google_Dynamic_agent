/**
 * Hides controls the signed-in person's role does not allow, by evaluating the
 * server's own route policy (`GET /api/auth/policy`) against the exact endpoint
 * each control calls. Presentation only: the server enforces every rule.
 */
import { useCallback, useMemo, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Eye } from "lucide-react";

import { get } from "@/api/client";
import { useAuthSession } from "@/lib/auth";
import { cn } from "@/lib/utils";

export type AccessKind = "public" | "user" | "any" | "admin" | "self" | "perm";

export interface PolicyRule {
  methods: string[];
  pattern: string;
  access: AccessKind;
  perms: string[];
  admin_ok: boolean;
}

export interface PolicyPermission {
  key: string;
  group: string;
  label: string;
  description: string;
  shared?: boolean | undefined;
}

export interface AuthPolicy {
  api_prefix: string;
  rules: PolicyRule[];
  permissions: PolicyPermission[];
}

export function usePolicy() {
  return useQuery({
    queryKey: ["auth", "policy"],
    queryFn: () => get<AuthPolicy>("/api/auth/policy"),
    staleTime: Infinity,
    gcTime: Infinity,
    retry: 2,
  });
}

interface CompiledRule extends PolicyRule {
  re: RegExp | null;
  methodSet: Set<string>;
}

/** Python's `(?P<name>...)` is not valid JavaScript; rewrite it as `(?<name>...)`. */
function toJsRegex(pattern: string): RegExp | null {
  try {
    return new RegExp(`^(?:${pattern.replace(/\(\?P</g, "(?<")})$`);
  } catch {
    return null;
  }
}

/** Returns `(method, path) => boolean`. False until the policy has loaded. */
export function useAllowed(): (method: string, path: string) => boolean {
  const { data: policy } = usePolicy();
  const { data: session } = useAuthSession();
  const compiled = useMemo<CompiledRule[]>(
    () =>
      (policy?.rules ?? []).map((r) => ({
        ...r,
        re: toJsRegex(r.pattern),
        methodSet: new Set(r.methods.map((m) => m.toUpperCase())),
      })),
    [policy],
  );
  const user = session?.user ?? null;
  const admin = session?.admin ?? null;
  const perms = useMemo(() => new Set(user?.permissions ?? []), [user]);
  const prefix = policy?.api_prefix ?? "/api";

  return useCallback(
    (method: string, path: string) => {
      if (!policy) return false;
      let p = path.split("?")[0] ?? path;
      if (prefix && p.startsWith(prefix)) p = p.slice(prefix.length) || "/";
      const m = method.toUpperCase();
      const rule = compiled.find(
        (r) => (r.methodSet.has(m) || r.methodSet.has("*")) && r.re?.test(p),
      );
      if (!rule) return false;
      switch (rule.access) {
        case "public":
        case "self":
          return true;
        case "user":
          return !!user;
        case "any":
          return !!user || !!admin;
        case "admin":
          return !!admin;
        case "perm":
          if (admin && rule.admin_ok) return true;
          return !!user && rule.perms.some((x) => perms.has(x));
        default:
          return false;
      }
    },
    [policy, prefix, compiled, user, admin, perms],
  );
}

/** True when any of the given endpoints is allowed. */
export function useAllowedAny(endpoints: Array<[string, string]>): boolean {
  const allowed = useAllowed();
  return endpoints.some(([m, p]) => allowed(m, p));
}

/** Renders `children` only when the server would accept `method path`; else `fallback`. */
export function Allowed({
  method,
  path,
  children,
  fallback = null,
}: {
  method: string;
  path: string;
  children: ReactNode;
  fallback?: ReactNode;
}) {
  const allowed = useAllowed();
  return <>{allowed(method, path) ? children : fallback}</>;
}

/** A small "View only" marker for pages and panels the role can read but not change. */
export function ViewOnlyBadge({
  className,
  label = "View only",
}: {
  className?: string | undefined;
  label?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border border-border bg-muted/50 px-2 py-0.5 text-[11px] font-medium text-muted-foreground",
        className,
      )}
      title="Your role can view this but not change it"
    >
      <Eye className="h-3 w-3" />
      {label}
    </span>
  );
}

/** Shows the view-only badge when `method path` is not allowed (and the policy has loaded). */
export function ViewOnlyIfDenied({
  method,
  path,
  className,
}: {
  method: string;
  path: string;
  className?: string;
}) {
  const { data: policy } = usePolicy();
  const allowed = useAllowed();
  if (!policy || allowed(method, path)) return null;
  return <ViewOnlyBadge className={className} />;
}

/** Wraps a form section: disables every control inside when the write is not allowed. */
export function ReadOnlyFieldset({
  method,
  path,
  children,
  className,
}: {
  method: string;
  path: string;
  children: ReactNode;
  className?: string | undefined;
}) {
  const allowed = useAllowed();
  const ok = allowed(method, path);
  return (
    <fieldset disabled={!ok} className={cn("min-w-0", !ok && "opacity-80", className)}>
      {children}
    </fieldset>
  );
}
