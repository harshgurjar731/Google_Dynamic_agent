/** `/forgot-password`: there is no self-service reset; resets are admin-issued links. */
import { createFileRoute, Link } from "@tanstack/react-router";
import { KeyRound, Link2, Lock } from "lucide-react";

import { AuthLayout, FormHeader } from "@/components/auth/AuthParts";
import { Button } from "@/components/ui/button";

export const Route = createFileRoute("/forgot-password")({
  head: () => ({ meta: [{ title: "Can't sign in — Agentic AI Design Patterns" }] }),
  component: ForgotPasswordPage,
});

const STEPS = [
  {
    icon: KeyRound,
    title: "Ask your platform administrator",
    body: "Passwords are reset by an administrator, who issues you a one-time reset link. No email is sent automatically.",
  },
  {
    icon: Link2,
    title: "Open the link they send you",
    body: "The link lets you choose a new password and signs you in. It works once and expires after a while.",
  },
  {
    icon: Lock,
    title: "Locked after too many attempts?",
    body: "Wait a few minutes and try again, or ask your administrator to unlock your account.",
  },
];

function ForgotPasswordPage() {
  return (
    <AuthLayout>
      <FormHeader
        title="Can't sign in?"
        description="There is no self-service password reset on this platform."
      />
      <ol className="space-y-4">
        {STEPS.map((s, i) => (
          <li key={s.title} className="flex gap-3" data-auth="field">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-border bg-muted/30">
              <s.icon className="h-4 w-4 text-muted-foreground" />
            </span>
            <div>
              <p className="text-sm font-medium">
                {i + 1}. {s.title}
              </p>
              <p className="mt-0.5 text-sm text-muted-foreground">{s.body}</p>
            </div>
          </li>
        ))}
      </ol>
      <Button asChild variant="outline" className="mt-6 w-full" data-auth="field">
        <Link to="/login">Back to sign in</Link>
      </Button>
    </AuthLayout>
  );
}
