/**
 * Session hooks and page-access rules. Mirrors the backend's app/auth/permissions.py.
 * This only keeps people from opening pages that would fail; the server enforces every rule.
 */
import { useCallback, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { authApi, type SessionResponse, type SessionUser } from "@/api/auth";

export const AUTH_EXPIRED_EVENT = "auth:expired";
export const SESSION_KEY = ["auth", "session"] as const;

export function useAuthSession() {
  const qc = useQueryClient();
  useEffect(() => {
    if (typeof window === "undefined") return;
    const onExpired = () => void qc.invalidateQueries({ queryKey: SESSION_KEY });
    window.addEventListener(AUTH_EXPIRED_EVENT, onExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, onExpired);
  }, [qc]);
  return useQuery({
    queryKey: SESSION_KEY,
    queryFn: authApi.session,
    staleTime: 60_000,
    refetchOnWindowFocus: true,
    retry: 1,
  });
}

export function useCurrentUser(): SessionUser | null {
  return useAuthSession().data?.user ?? null;
}

export function useCurrentAdmin(): SessionUser | null {
  return useAuthSession().data?.admin ?? null;
}

/** `useCan()(...perms)`: any one permission is enough. */
export function useCan(): (...perms: string[]) => boolean {
  const user = useCurrentUser();
  return useCallback(
    (...perms: string[]) => {
      if (!user) return false;
      const own = new Set(user.permissions ?? []);
      return perms.length === 0 || perms.some((p) => own.has(p));
    },
    [user],
  );
}

export function useRefreshSession(): () => Promise<void> {
  const qc = useQueryClient();
  return useCallback(() => qc.invalidateQueries({ queryKey: SESSION_KEY }), [qc]);
}

export function setSessionData(qc: ReturnType<typeof useQueryClient>, data: SessionResponse): void {
  qc.setQueryData(SESSION_KEY, data);
}

export const PAGE_PERMISSIONS: Array<[prefix: string, perms: string[]]> = [
  ["/workflows", ["workflows.view"]],
  ["/playground", ["chat.use", "orchestrator.use"]],
  ["/agents", ["agents.view"]],
  ["/tools", ["tools.view"]],
  ["/connectors", ["connectors.view"]],
  ["/mcp", ["connectors.view"]],
  [
    "/databases",
    ["vault.view", "vault.manage", "workflows.manage", "tools.manage", "connectors.view"],
  ],
  ["/rules", ["rules.view"]],
  ["/reviews", ["reviews.view"]],
  ["/logs", ["logs.view"]],
  ["/ontology", ["catalog.view"]],
  ["/processes", ["catalog.view"]],
  ["/knowledge", ["knowledge.view"]],
  ["/industry-knowledge", ["knowledge.view"]],
  ["/libraries", ["knowledge.view"]],
  ["/remote-servers", ["remote_servers.view"]],
  ["/settings", ["settings.view"]],
];

export const WRITE_PAGES: Array<[pattern: RegExp, perms: string[]]> = [
  [/^\/workflows\/new(\/|$)/, ["workflows.manage"]],
  [/^\/workflows\/[^/]+\/(edit|refine)(\/|$)/, ["workflows.manage"]],
  [/^\/remote-servers\/new(\/|$)/, ["remote_servers.manage"]],
];

function matchesPrefix(path: string, prefix: string): boolean {
  return path === prefix || path.startsWith(`${prefix}/`);
}

/** The permissions a page needs (any one is enough); null means open to everyone signed in. */
export function pagePermissions(path: string): string[] | null {
  const p = (path.split("?")[0] ?? path).replace(/\/+$/, "") || "/";
  if (p === "/") return ["orchestrator.use"];
  for (const [re, perms] of WRITE_PAGES) if (re.test(p)) return perms;
  for (const [prefix, perms] of PAGE_PERMISSIONS) if (matchesPrefix(p, prefix)) return perms;
  return null;
}

export function canOpen(user: SessionUser | null | undefined, path: string): boolean {
  if (isPublicPath(path)) return true;
  if (!user) return false;
  const need = pagePermissions(path);
  if (!need) return true;
  const own = new Set(user.permissions ?? []);
  return need.some((p) => own.has(p));
}

export const PUBLIC_PATHS = [
  "/welcome",
  "/login",
  "/forgot-password",
  "/invite/",
  "/reset-password/",
  "/admin/login",
];

export function isPublicPath(path: string): boolean {
  const p = path.split("?")[0] ?? path;
  return PUBLIC_PATHS.some((pub) =>
    pub.endsWith("/") ? p.startsWith(pub) : p === pub || p === `${pub}/`,
  );
}

/** Only same-site paths (starting "/", not "//") that are not public pages. */
export function safeNext(next: string | null | undefined): string {
  if (!next || typeof next !== "string") return "/";
  if (!next.startsWith("/") || next.startsWith("//")) return "/";
  if (isPublicPath(next)) return "/";
  return next;
}

export function initials(name: string | null | undefined): string {
  const parts = String(name ?? "")
    .trim()
    .split(/[\s@._-]+/)
    .filter(Boolean);
  if (!parts.length) return "?";
  const first = parts[0]?.[0] ?? "";
  const second = parts.length > 1 ? (parts[parts.length - 1]?.[0] ?? "") : (parts[0]?.[1] ?? "");
  return (first + second).toUpperCase();
}
