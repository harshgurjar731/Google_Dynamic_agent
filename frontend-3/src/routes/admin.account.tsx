/** `/admin/account`: the platform admin's own password and sessions. */
import { createFileRoute } from "@tanstack/react-router";

import { adminApi } from "@/api/auth";
import { AdminPage, PageHeader } from "@/components/admin/parts";
import { PasswordCard, SessionsCard } from "@/components/auth/AccountCards";
import { useCurrentAdmin } from "@/lib/auth";

export const Route = createFileRoute("/admin/account")({
  head: () => ({ meta: [{ title: "Account — Admin console" }] }),
  component: AdminAccountPage,
});

function AdminAccountPage() {
  const admin = useCurrentAdmin();
  return (
    <AdminPage className="max-w-3xl">
      <PageHeader title="Your admin account" description={admin?.email} />
      <PasswordCard onChange={(current, next) => adminApi.changePassword(current, next)} />
      <SessionsCard
        queryKey={["admin", "sessions"]}
        list={adminApi.sessions}
        revoke={adminApi.revokeSession}
      />
    </AdminPage>
  );
}
