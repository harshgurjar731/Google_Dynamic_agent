/** `/account`: profile, password, active sessions, workspace switching and signing out everywhere. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Check, LogOut } from "lucide-react";
import { toast } from "sonner";

import { authApi } from "@/api/auth";
import { errorMessage } from "@/api/client";
import { Card, PasswordCard, ProfileCard, SessionsCard } from "@/components/auth/AccountCards";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { SESSION_KEY, setSessionData, useCurrentUser } from "@/lib/auth";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/account")({
  head: () => ({ meta: [{ title: "Account — Agentic AI Design Patterns" }] }),
  component: AccountPage,
});

function WorkspacesCard() {
  const user = useCurrentUser();
  const qc = useQueryClient();
  const current = user?.workspace?.id ?? null;
  const switchTo = useMutation({
    mutationFn: (id: string) => authApi.switchWorkspace(id),
    onSuccess: (data, id) => {
      setSessionData(qc, data);
      // Everything on screen belongs to the old workspace.
      void qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== SESSION_KEY[0] });
      const name = user?.workspaces?.find((w) => w.workspace_id === id)?.workspace_name;
      toast.success(name ? `Switched to ${name}` : "Workspace switched");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const list = user?.workspaces ?? [];
  return (
    <Card
      title="Workspaces"
      description="Each workspace is a team with its own data, agents and workflows."
    >
      {list.length === 0 ? (
        <p className="text-sm text-muted-foreground">You are not a member of any workspace.</p>
      ) : (
        <ul className="divide-y divide-border">
          {list.map((w) => {
            const active = w.workspace_id === current;
            return (
              <li
                key={w.workspace_id}
                className="flex items-center justify-between gap-2 py-2 text-sm"
              >
                <div className="min-w-0">
                  <p className={cn("truncate", active && "font-medium")}>{w.workspace_name}</p>
                  <p className="text-xs text-muted-foreground">
                    {w.role_name ?? "No role"}
                    {w.workspace_disabled ? " · disabled" : ""}
                  </p>
                </div>
                {active ? (
                  <span className="flex items-center gap-1 text-xs text-primary">
                    <Check className="h-3.5 w-3.5" /> Current
                  </span>
                ) : (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={switchTo.isPending || !!w.workspace_disabled}
                    onClick={() => switchTo.mutate(w.workspace_id)}
                  >
                    Switch
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

function AccountPage() {
  const user = useCurrentUser();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const logoutAll = useMutation({
    mutationFn: authApi.logoutAll,
    onSuccess: async () => {
      toast.success("Signed out everywhere");
      await qc.invalidateQueries({ queryKey: SESSION_KEY });
      void navigate({ to: "/login" as never });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (!user) return null;
  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <PageHeader eyebrow="Account" title={user.name || user.email} description={user.email} />
      <ProfileCard
        email={user.email}
        name={user.name}
        onSave={(name) => authApi.updateProfile(name)}
      />
      <WorkspacesCard />
      {/* A password change ends the other sessions on the server. */}
      <PasswordCard onChange={(current, next) => authApi.changePassword(current, next)} />
      <SessionsCard
        queryKey={["auth", "sessions"]}
        list={authApi.sessions}
        revoke={authApi.revokeSession}
      />
      <Card
        title="Sign out everywhere"
        description="Ends every session of yours, on every device, including this one."
        action={
          <Button
            variant="outline"
            size="sm"
            disabled={logoutAll.isPending}
            onClick={() => logoutAll.mutate()}
          >
            <LogOut /> Sign out everywhere
          </Button>
        }
      >
        <span />
      </Card>
    </div>
  );
}
