/** `/welcome`: the public landing page, reachable even when signed in. */
import { createFileRoute } from "@tanstack/react-router";

import { LandingPage } from "@/components/landing/LandingPage";
import { PROVIDER } from "@/lib/provider";

export const Route = createFileRoute("/welcome")({
  head: () => ({
    meta: [
      { title: "Agentic AI control plane — Welcome" },
      {
        name: "description",
        content: `Describe the outcome; the platform designs the agents, builds their tools and composes the workflow on ${PROVIDER.cloud} — one workspace per team, every step traced.`,
      },
    ],
  }),
  component: LandingPage,
});
