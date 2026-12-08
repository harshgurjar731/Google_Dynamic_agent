/** `/remote-servers/new`: add a remote server — pick a provider and fill its form. Brev provisioning streams its log on the server's Settings tab. */
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ChevronLeft } from "lucide-react";

import { useProviderCatalog } from "@/components/remote-servers/ProviderAccounts";
import { ServerForm } from "@/components/remote-servers/ServerForm";
import { PageHeader } from "@/components/shared/PageHeader";
import { ErrorState } from "@/components/ui/ErrorState";
import { Skeleton } from "@/components/ui/skeleton";

export const Route = createFileRoute("/remote-servers/new")({
  head: () => ({ meta: [{ title: "Add Remote Server — Agentic AI Design Patterns" }] }),
  component: NewRemoteServerPage,
});

function NewRemoteServerPage() {
  const navigate = useNavigate();
  const catalog = useProviderCatalog();
  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <Link
        to="/remote-servers"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="h-3.5 w-3.5" /> Remote Servers
      </Link>
      <PageHeader
        title="Add a remote server"
        description="Choose what it is for and where it runs; the connection is checked before it is saved."
      />
      {catalog.isLoading ? (
        <Skeleton className="h-96" />
      ) : catalog.error ? (
        <ErrorState error={catalog.error} onRetry={() => void catalog.refetch()} />
      ) : (
        <ServerForm
          onSaved={(s) =>
            void navigate({
              to: "/remote-servers/$id",
              params: { id: String(s.id) },
              search: s.provision_deployment_id ? { tab: "settings" } : {},
            })
          }
          onCancel={() => void navigate({ to: "/remote-servers" })}
        />
      )}
    </div>
  );
}
