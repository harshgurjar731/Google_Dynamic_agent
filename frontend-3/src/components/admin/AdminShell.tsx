/**
 * The admin console chrome: a sidebar menu by section, the header (crumbs, theme, account),
 * and a forced password change that blocks the console for bootstrap admins.
 */
import { useState, type FormEvent, type ReactNode } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouterState } from "@tanstack/react-router";
import {
  Activity,
  Building2,
  HeartPulse,
  LayoutDashboard,
  LogOut,
  Menu,
  ScrollText,
  Settings,
  ShieldCheck,
  UserCog,
  Users,
  type LucideIcon,
} from "lucide-react";

import { adminApi, type SessionUser } from "@/api/auth";
import { errorMessage } from "@/api/client";
import {
  AuthLayout,
  BrandMark,
  FormError,
  FormHeader,
  PasswordField,
  PasswordMatch,
  SubmitButton,
} from "@/components/auth/AuthParts";
import { Breadcrumb, HeaderBar } from "@/components/layout/AppHeader";
import {
  footerButton,
  headerIconButton,
  NavLink,
  NavSection,
} from "@/components/layout/NavSection";
import { routeCrumbs, usePageCrumbStore, type Crumb } from "@/components/layout/pageCrumbs";
import { ThemeToggle } from "@/components/layout/ThemeToggle";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { initials, SESSION_KEY } from "@/lib/auth";
import { cn } from "@/lib/utils";

interface AdminItem {
  to: string;
  label: string;
  icon: LucideIcon;
}

const MENU: Array<{ label: string; items: AdminItem[] }> = [
  { label: "Platform", items: [{ to: "/admin", label: "Overview", icon: LayoutDashboard }] },
  {
    label: "Tenancy",
    items: [
      { to: "/admin/workspaces", label: "Workspaces", icon: Building2 },
      { to: "/admin/users", label: "Users", icon: Users },
      { to: "/admin/roles", label: "Roles", icon: ShieldCheck },
      { to: "/admin/admins", label: "Admins", icon: UserCog },
    ],
  },
  {
    label: "Oversight",
    items: [
      { to: "/admin/audit", label: "Audit", icon: ScrollText },
      { to: "/admin/logs", label: "Logs", icon: Activity },
      { to: "/admin/health", label: "Health", icon: HeartPulse },
    ],
  },
  { label: "Configuration", items: [{ to: "/settings", label: "Settings", icon: Settings }] },
];

const ALL = MENU.flatMap((s) => s.items);

function activeItem(pathname: string): AdminItem | null {
  let best: AdminItem | null = null;
  for (const i of ALL) {
    const hit = pathname === i.to || pathname.startsWith(`${i.to}/`);
    if (hit && (!best || i.to.length > best.to.length)) best = i;
  }
  return best;
}

function AdminMenu({ pathname, onNavigate }: { pathname: string; onNavigate?: () => void }) {
  const active = activeItem(pathname);
  return (
    <div className="flex h-full flex-col">
      <div className="flex h-14 shrink-0 items-center gap-2.5 border-b border-border px-3">
        <BrandMark className="h-8 w-8" />
        <span className="leading-tight">
          <span className="block font-display text-sm font-bold">Admin console</span>
          <span className="block text-[11px] text-muted-foreground">Platform administration</span>
        </span>
      </div>
      <nav className="custom-scrollbar flex-1 space-y-1 overflow-y-auto px-2 py-2">
        {MENU.map((s) => (
          <NavSection key={s.label} label={s.label}>
            {s.items.map((i) => (
              <NavLink
                key={i.to}
                to={i.to}
                label={i.label}
                icon={i.icon}
                active={active?.to === i.to}
                onClick={onNavigate}
              />
            ))}
          </NavSection>
        ))}
      </nav>
      <div className="border-t border-border p-2">
        <SignOut />
      </div>
    </div>
  );
}

function SignOut() {
  const logout = useMutation({
    mutationFn: () => adminApi.logout(),
    onSettled: () => window.location.assign("/admin/login"),
  });
  return (
    <button
      type="button"
      className={footerButton}
      onClick={() => logout.mutate()}
      disabled={logout.isPending}
    >
      <LogOut className="h-4 w-4" /> Sign out
    </button>
  );
}

function ForcedPasswordChange() {
  const qc = useQueryClient();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const change = useMutation({
    mutationFn: () => adminApi.changePassword(current, next),
    onSuccess: () => qc.invalidateQueries({ queryKey: SESSION_KEY }),
    onError: (e) => setError(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (next.length < 8) return setError("Use at least 8 characters.");
    if (next !== confirm) return setError("The passwords don't match.");
    if (next === current) return setError("Choose a password different from the current one.");
    change.mutate();
  };
  return (
    <AuthLayout variant="admin">
      <form onSubmit={submit} className="space-y-4">
        <FormHeader
          title="Set a new password"
          description="This admin account was created with a temporary password. Choose your own before continuing."
        />
        <PasswordField label="Current password" value={current} onChange={setCurrent} />
        <PasswordField
          label="New password"
          value={next}
          onChange={setNext}
          showStrength
          autoComplete="new-password"
        />
        <PasswordField
          label="Confirm new password"
          value={confirm}
          onChange={setConfirm}
          autoComplete="new-password"
        />
        <PasswordMatch password={next} confirm={confirm} />
        <FormError message={error} />
        <SubmitButton pending={change.isPending}>Save and continue</SubmitButton>
      </form>
    </AuthLayout>
  );
}

export function AdminShell({ admin, children }: { admin: SessionUser; children: ReactNode }) {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const [mobileOpen, setMobileOpen] = useState(false);
  const { path, crumbs: pageCrumbs } = usePageCrumbStore();
  if (admin.must_change_password) return <ForcedPasswordChange />;

  const active = activeItem(pathname);
  const rest =
    active && pathname !== active.to ? routeCrumbs(pathname.slice(active.to.length) || "/") : [];
  const crumbs: Crumb[] = path === pathname && pageCrumbs ? pageCrumbs : rest;
  const root: Crumb | null = active
    ? { label: active.label, to: active.to }
    : { label: "Admin", to: "/admin" };

  return (
    <div className="flex min-h-screen bg-background">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 border-r border-border bg-sidebar md:block">
        <AdminMenu pathname={pathname} />
      </aside>
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetContent side="left" className="w-72 p-0">
          <SheetTitle className="sr-only">Admin menu</SheetTitle>
          <AdminMenu pathname={pathname} onNavigate={() => setMobileOpen(false)} />
        </SheetContent>
      </Sheet>
      <div className="flex min-w-0 flex-1 flex-col">
        <HeaderBar
          left={
            <>
              <button
                type="button"
                className={cn(headerIconButton, "md:hidden")}
                onClick={() => setMobileOpen(true)}
                aria-label="Open menu"
              >
                <Menu className="h-4 w-4" />
              </button>
              <Breadcrumb root={root} crumbs={crumbs} />
            </>
          }
          right={
            <>
              <ThemeToggle />
              <span
                className="flex h-8 w-8 items-center justify-center rounded-full border border-border bg-muted/40 text-[11px] font-semibold"
                title={`${admin.name || admin.email} (admin)`}
              >
                {initials(admin.name || admin.email)}
              </span>
            </>
          }
        />
        <main className="min-w-0 flex-1">{children}</main>
      </div>
    </div>
  );
}
