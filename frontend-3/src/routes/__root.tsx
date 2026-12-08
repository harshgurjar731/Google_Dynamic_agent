/**
 * The root route and app shell: document head and theme boot script, the query provider, the auth
 * gate that decides which chrome a page gets, the app shell (sidebar, header, guarded outlet,
 * progress UI, global run watchers), the 404 page and the error boundary.
 *
 * The gate only decides what to show; the API enforces every rule.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  HeadContent,
  Link,
  Navigate,
  Outlet,
  Scripts,
  useLocation,
  useRouter,
  type ErrorComponentProps,
} from "@tanstack/react-router";
import { AlertTriangle, RefreshCw, WifiOff } from "lucide-react";

import { errorMessage } from "@/api/client";
import { ActivityTray } from "@/components/activity/ActivityTray";
import { TopProgressBar } from "@/components/activity/TopProgressBar";
import { AdminShell } from "@/components/admin/AdminShell";
import { NoAccess, Splash } from "@/components/auth/AuthParts";
import { LandingPage } from "@/components/landing/LandingPage";
import { AppConfigApplier } from "@/components/layout/AppConfigApplier";
import { AppHeader } from "@/components/layout/AppHeader";
import { NAV_ITEMS } from "@/components/layout/nav-items";
import { Sidebar } from "@/components/layout/Sidebar";
import { BackgroundRuns } from "@/components/runs/BackgroundRuns";
import { ExecutionWatcher } from "@/components/runs/ExecutionWatcher";
import { RunQuestions } from "@/components/runs/RunQuestions";
import { useResizablePanel } from "@/components/shared/ResizeHandle";
import { Button } from "@/components/ui/button";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { canOpen, isPublicPath, useAuthSession } from "@/lib/auth";
import { usePageTransition } from "@/lib/gsap";
import { reportLovableError } from "@/lib/lovable-error-reporting";
import { installOpTracking } from "@/lib/ops/tracker";
import { THEME_BOOT_SCRIPT } from "@/lib/theme";
import { useUiConfig } from "@/lib/uiConfig";
import appCss from "@/styles.css?url";

// Every request reports live progress from the first one on.
installOpTracking();

const TITLE = "Agentic AI Design Patterns — Control Plane";
const DESCRIPTION =
  "Design, orchestrate and observe AI agents, tools, workflows and knowledge graphs from one control plane.";

export const Route = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  head: () => ({
    meta: [
      { charSet: "utf-8" },
      { name: "viewport", content: "width=device-width, initial-scale=1" },
      { title: TITLE },
      { name: "description", content: DESCRIPTION },
      { property: "og:title", content: TITLE },
      { property: "og:description", content: DESCRIPTION },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary" },
      { name: "twitter:title", content: TITLE },
      { name: "twitter:description", content: DESCRIPTION },
    ],
    links: [
      { rel: "stylesheet", href: appCss },
      { rel: "icon", type: "image/svg+xml", href: "/favicon.svg" },
      { rel: "preconnect", href: "https://fonts.googleapis.com" },
      { rel: "preconnect", href: "https://fonts.gstatic.com", crossOrigin: "anonymous" },
      {
        rel: "stylesheet",
        href: "https://fonts.googleapis.com/css2?family=Rubik:wght@400;500;600&family=Space+Mono:wght@400;700&display=swap",
      },
    ],
  }),
  shellComponent: RootShell,
  component: RootComponent,
  notFoundComponent: NotFoundComponent,
  errorComponent: ErrorComponent,
});

/** The server-rendered <html> and the live one differ on purpose: the boot script sets the theme first. */
function RootShell({ children }: { children: ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT_SCRIPT }} />
        <HeadContent />
      </head>
      <body>
        {children}
        <Scripts />
      </body>
    </html>
  );
}

function AppToaster() {
  const ui = useUiConfig();
  return (
    <Toaster
      position={
        ui.UI_TOAST_POSITION as
          "top-right" | "top-left" | "bottom-right" | "bottom-left" | "top-center" | "bottom-center"
      }
      closeButton
    />
  );
}

function RootComponent() {
  const { queryClient } = Route.useRouteContext();
  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider delayDuration={200}>
        <AppConfigApplier />
        <AuthGate />
        <AppToaster />
      </TooltipProvider>
    </QueryClientProvider>
  );
}

function useMounted(): boolean {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  return mounted;
}

function Unreachable({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-3 p-8 text-center">
      <span className="flex h-12 w-12 items-center justify-center rounded-full border border-border bg-muted/30">
        <WifiOff className="h-5 w-5 text-muted-foreground" />
      </span>
      <h1 className="font-display text-xl font-bold">Can't reach the platform</h1>
      <p className="max-w-md text-sm text-muted-foreground">{errorMessage(error)}</p>
      <Button variant="outline" onClick={onRetry}>
        <RefreshCw /> Try again
      </Button>
    </div>
  );
}

function withNext(to: string, pathname: string, search: string): string {
  return `${to}?next=${encodeURIComponent(pathname + search)}`;
}

/** Decides which chrome a page gets. The order matters. */
function AuthGate() {
  const location = useLocation();
  const mounted = useMounted();
  const session = useAuthSession();
  const pathname = location.pathname;
  const search = typeof location.searchStr === "string" ? location.searchStr : "";

  if (isPublicPath(pathname)) return <Outlet />;
  if (!mounted || session.isLoading) return <Splash />;
  if (session.error && !session.data)
    return <Unreachable error={session.error} onRetry={() => void session.refetch()} />;

  const user = session.data?.user ?? null;
  const admin = session.data?.admin ?? null;

  if (pathname === "/admin" || pathname.startsWith("/admin/")) {
    if (!admin)
      return <Navigate to={withNext("/admin/login", pathname, search) as never} replace />;
    return (
      <AdminShell admin={admin}>
        <Outlet />
      </AdminShell>
    );
  }

  if (!user) {
    if (admin && (pathname === "/settings" || pathname.startsWith("/settings/")))
      return (
        <AdminShell admin={admin}>
          <Outlet />
        </AdminShell>
      );
    if (admin && pathname === "/health") return <Navigate to={"/admin/health" as never} replace />;
    if (pathname === "/") return <LandingPage />;
    return <Navigate to={withNext("/login", pathname, search) as never} replace />;
  }

  return <AppShell />;
}

function GuardedOutlet() {
  const { pathname } = useLocation();
  const session = useAuthSession();
  const user = session.data?.user ?? null;
  // `admin` is null when the admin session belongs to someone else, so it is never borrowed.
  const canEditSettings = !!session.data?.admin;

  if (!canOpen(user, pathname)) {
    if (pathname === "/") {
      const first = NAV_ITEMS.find((item) => item.to !== "/" && canOpen(user, item.to));
      if (first) return <Navigate to={first.to as never} replace />;
    }
    return <NoAccess workspace={user?.workspace?.name} role={user?.workspace?.role_name} />;
  }

  return (
    <>
      {pathname.startsWith("/settings") && !canEditSettings && (
        <div className="mb-4 rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-300">
          Platform settings are read-only here: changing them needs a platform admin signed in to
          the admin console. Document templates, Tool safety and Vault follow your workspace role.
        </div>
      )}
      <Outlet />
    </>
  );
}

const COLLAPSED_WIDTH = 64;

function AppShell() {
  const ui = useUiConfig();
  const { pathname } = useLocation();
  const mainRef = useRef<HTMLElement | null>(null);
  usePageTransition(mainRef, pathname);

  // Follows the setting until the user toggles it.
  const [userCollapsed, setUserCollapsed] = useState<boolean | null>(null);
  const collapsed = userCollapsed ?? !!ui.UI_SIDEBAR_COLLAPSED;
  const [mobileOpen, setMobileOpen] = useState(false);
  const nav = useResizablePanel({
    storageKey: "nav",
    defaultWidth: 248,
    min: 200,
    max: 400,
    edge: "right",
  });

  useEffect(() => setMobileOpen(false), [pathname]);

  const navWidth = collapsed ? COLLAPSED_WIDTH : nav.width;
  return (
    <>
      <div
        className="relative flex min-h-screen"
        style={{ ["--nav-w" as string]: `${navWidth}px` }}
      >
        {ui.UI_BACKGROUND_EFFECTS && (
          <>
            <div aria-hidden className="app-atmosphere pointer-events-none fixed inset-0 -z-10" />
            <div aria-hidden className="grid-backdrop pointer-events-none fixed inset-0 -z-10" />
          </>
        )}
        <Sidebar
          collapsed={collapsed}
          mobileOpen={mobileOpen}
          onCloseMobile={() => setMobileOpen(false)}
          resize={nav}
        />
        <div className="flex min-w-0 flex-1 flex-col">
          <AppHeader
            collapsed={collapsed}
            onToggleCollapsed={() => setUserCollapsed(!collapsed)}
            onOpenMobile={() => setMobileOpen(true)}
          />
          <main ref={mainRef} className="min-w-0 flex-1 px-4 py-6 sm:px-6 lg:px-8">
            <GuardedOutlet />
          </main>
        </div>
        <TopProgressBar />
        <ActivityTray />
      </div>
      <BackgroundRuns />
      <ExecutionWatcher />
      <RunQuestions />
    </>
  );
}

function NotFoundComponent() {
  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center gap-2 p-8 text-center">
      <p className="font-mono text-5xl font-bold text-muted-foreground">404</p>
      <h1 className="font-display text-xl font-bold">Page not found</h1>
      <p className="text-sm text-muted-foreground">This route isn't part of the control plane.</p>
      <Button asChild variant="outline" className="mt-2">
        <Link to="/">Back to Orchestrator</Link>
      </Button>
    </div>
  );
}

function ErrorComponent({ error, reset }: ErrorComponentProps) {
  const router = useRouter();
  useEffect(() => {
    reportLovableError(error, { boundary: "root" });
  }, [error]);
  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center gap-3 p-8 text-center">
      <AlertTriangle className="h-8 w-8 text-red-400" />
      <h1 className="font-display text-xl font-bold">This page didn't load</h1>
      <p className="max-w-md text-sm break-words text-muted-foreground">{errorMessage(error)}</p>
      <div className="flex gap-2">
        <Button
          onClick={() => {
            void router.invalidate();
            reset();
          }}
        >
          <RefreshCw /> Try again
        </Button>
        <Button asChild variant="outline">
          <Link to="/">Go home</Link>
        </Button>
      </div>
    </div>
  );
}
