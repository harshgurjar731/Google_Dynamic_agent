/** `/admin/login`: platform admin sign-in, which goes to the safe `next` path (default `/admin`). */
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";

import { adminApi, authApi } from "@/api/auth";
import { errorMessage } from "@/api/client";
import {
  AuthLayout,
  FormError,
  FormHeader,
  PasswordField,
  SubmitButton,
  TextField,
} from "@/components/auth/AuthParts";
import { safeNext, setSessionData } from "@/lib/auth";

export const Route = createFileRoute("/admin/login")({
  validateSearch: (search: Record<string, unknown>): { next?: string } =>
    typeof search["next"] === "string" ? { next: search["next"] } : {},
  head: () => ({ meta: [{ title: "Admin sign in — Agentic AI Design Patterns" }] }),
  component: AdminLoginPage,
});

function adminNext(next: string | undefined): string {
  const target = safeNext(next);
  return target === "/" ? "/admin" : target;
}

function AdminLoginPage() {
  const { next } = Route.useSearch();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setPending(true);
    setError(null);
    try {
      // A bootstrap admin who must change their password is asked to by the admin shell.
      await adminApi.login(email.trim(), password);
      setSessionData(qc, await authApi.session());
      void navigate({ to: adminNext(next) as never, replace: true });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  };

  return (
    <AuthLayout variant="admin">
      <FormHeader
        title="Admin sign in"
        description="For platform administrators. Workspace members sign in on the main sign-in page."
      />
      <form className="space-y-4" onSubmit={(e) => void submit(e)}>
        <FormError message={error} />
        <TextField
          label="Email"
          type="email"
          autoComplete="username"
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
      </form>
    </AuthLayout>
  );
}
