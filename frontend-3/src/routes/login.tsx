/** `/login`: user sign-in. On success it goes to the safe `next` path. */
import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";

import { authApi } from "@/api/auth";
import { errorMessage } from "@/api/client";
import {
  AuthLayout,
  FormError,
  FormHeader,
  PasswordField,
  SubmitButton,
  TextField,
} from "@/components/auth/AuthParts";
import { safeNext, SESSION_KEY, setSessionData, useAuthSession } from "@/lib/auth";

export const Route = createFileRoute("/login")({
  validateSearch: (search: Record<string, unknown>): { next?: string } =>
    typeof search["next"] === "string" ? { next: search["next"] } : {},
  head: () => ({ meta: [{ title: "Sign in — Agentic AI Design Patterns" }] }),
  component: LoginPage,
});

function LoginPage() {
  const { next } = Route.useSearch();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const session = useAuthSession();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Someone already signed in goes straight through.
  useEffect(() => {
    if (session.data?.user) void navigate({ to: safeNext(next) as never, replace: true });
  }, [session.data?.user, next, navigate]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setPending(true);
    setError(null);
    try {
      await authApi.login(email.trim(), password);
      setSessionData(qc, await authApi.session());
      await qc.invalidateQueries({ queryKey: SESSION_KEY });
      void navigate({ to: safeNext(next) as never, replace: true });
    } catch (err) {
      // Lockout and rate-limit messages come from the server as they are.
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  };

  return (
    <AuthLayout>
      <FormHeader
        title="Sign in"
        description="Use the email and password your administrator set up for you."
      />
      <form className="space-y-4" onSubmit={(e) => void submit(e)}>
        <FormError message={error} />
        <TextField
          label="Email"
          type="email"
          autoComplete="email"
          value={email}
          onChange={setEmail}
          required
          autoFocus
        />
        <PasswordField
          label="Password"
          autoComplete="current-password"
          value={password}
          onChange={setPassword}
        />
        <SubmitButton pending={pending} disabled={!email.trim() || !password}>
          Sign in
        </SubmitButton>
        <p className="text-center text-xs text-muted-foreground" data-auth="field">
          <Link to="/forgot-password" className="hover:text-foreground hover:underline">
            Can't sign in?
          </Link>
        </p>
      </form>
    </AuthLayout>
  );
}
