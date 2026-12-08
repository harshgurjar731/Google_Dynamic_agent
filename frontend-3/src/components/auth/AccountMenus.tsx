/**
 * The header's workspace switcher and user menu. Switching workspaces does a full reload to
 * home, because everything cached belongs to the old workspace.
 */
import { useMutation } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Building2, Check, ChevronsUpDown, LogOut, ShieldCheck, User } from "lucide-react";
import { toast } from "sonner";

import { authApi } from "@/api/auth";
import { errorMessage } from "@/api/client";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { initials, useCurrentAdmin, useCurrentUser } from "@/lib/auth";
import { cn } from "@/lib/utils";

function reloadHome(): void {
  if (typeof window !== "undefined") window.location.assign("/");
}

export function WorkspaceSwitcher({ compact = false }: { compact?: boolean }) {
  const user = useCurrentUser();
  const switchTo = useMutation({
    mutationFn: (id: string) => authApi.switchWorkspace(id),
    onSuccess: (data) => {
      toast.success(`Switched to ${data.user?.workspace?.name ?? "workspace"}`);
      reloadHome();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (!user?.workspace) return null;
  const memberships = (user.workspaces ?? []).filter((w) => !w.workspace_disabled);
  const label = (
    <span className="flex min-w-0 items-center gap-2">
      <Building2 className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      {!compact && <span className="truncate">{user.workspace.name}</span>}
    </span>
  );
  if (memberships.length <= 1) {
    return (
      <div
        className="flex h-8 min-w-0 items-center rounded-md px-2 text-xs text-muted-foreground"
        title={`${user.workspace.name}${user.workspace.role_name ? ` · ${user.workspace.role_name}` : ""}`}
      >
        {label}
      </div>
    );
  }
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        className="flex h-8 min-w-0 items-center gap-1.5 rounded-md border border-transparent px-2 text-xs hover:border-border hover:bg-accent"
        disabled={switchTo.isPending}
        title="Switch workspace"
      >
        {label}
        {!compact && <ChevronsUpDown className="h-3 w-3 shrink-0 text-muted-foreground" />}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-60">
        <DropdownMenuLabel className="text-xs text-muted-foreground">Workspaces</DropdownMenuLabel>
        {memberships.map((m) => {
          const current = m.workspace_id === user.workspace?.id;
          return (
            <DropdownMenuItem
              key={m.workspace_id}
              disabled={current}
              onSelect={() => !current && switchTo.mutate(m.workspace_id)}
              className="flex items-center gap-2"
            >
              <Check className={cn("h-3.5 w-3.5", current ? "opacity-100" : "opacity-0")} />
              <span className="min-w-0 flex-1 truncate">{m.workspace_name}</span>
              {m.role_name && (
                <span className="text-[10px] text-muted-foreground">{m.role_name}</span>
              )}
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function UserMenu() {
  const user = useCurrentUser();
  const admin = useCurrentAdmin();
  const logout = useMutation({
    mutationFn: () => authApi.logout(),
    onSettled: () => {
      if (typeof window !== "undefined") window.location.assign("/login");
    },
  });
  const person = user ?? admin;
  if (!person) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        className="flex h-8 w-8 items-center justify-center rounded-full border border-border bg-muted/40 text-[11px] font-semibold hover:border-border-strong"
        aria-label="Account"
      >
        {initials(person.name || person.email)}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-60">
        <DropdownMenuLabel className="space-y-0.5">
          <p className="truncate text-sm">{person.name || person.email}</p>
          <p className="truncate text-xs font-normal text-muted-foreground">{person.email}</p>
          {user?.workspace?.role_name && (
            <p className="truncate text-[11px] font-normal text-muted-foreground">
              {user.workspace.role_name} · {user.workspace.name}
            </p>
          )}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {user && (
          <DropdownMenuItem asChild>
            <Link to="/account">
              <User className="h-4 w-4" /> Account
            </Link>
          </DropdownMenuItem>
        )}
        {admin && (
          <DropdownMenuItem asChild>
            <Link to="/admin">
              <ShieldCheck className="h-4 w-4" /> Admin console
            </Link>
          </DropdownMenuItem>
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => logout.mutate()} disabled={logout.isPending}>
          <LogOut className="h-4 w-4" /> Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
