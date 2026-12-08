/**
 * Accepts an invite or password-reset link, for `/invite/$token` and `/reset-password/$token`.
 * The server knows which kind the token is.
 */
import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { Loader2 } from "lucide-react";

import { authApi } from "@/api/auth";
import { errorMessage } from "@/api/client";
import { Button } from "@/components/ui/button";
import { setSessionData } from "@/lib/auth";

import {
  AuthLayout,
  FormError,
  FormHeader,
  PasswordField,
  PasswordMatch,
  SubmitButton,
  TextField,
} from "./AuthParts";

export function AcceptLinkPage({ token }: { token: string }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const info = useQuery({
    queryKey: ["auth", "link", token],
    queryFn: () => authApi.linkInfo(token),
    retry: false,
  });
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);

  const isAdmin = info.data?.account_kind === "admin";
  const isInvite = info.data?.kind === "invite";

  const accept = useMutation({
    mutationFn: () =>
      authApi.acceptLink(token, password, isInvite && name.trim() ? name.trim() : undefined),
    onSuccess: async (data) => {
      setSessionData(qc, data);
      await qc.invalidateQueries({ queryKey: ["auth", "session"] });
      void navigate({ to: isAdmin ? "/admin" : "/" });
    },
    onError: (e) => setError(errorMessage(e)),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (password.length < 8) return setError("Use at least 8 characters.");
    if (password !== confirm) return setError("The passwords don't match.");
    accept.mutate();
  };

  return (
    <AuthLayout variant={isAdmin ? "admin" : "user"}>
      {info.isLoading ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Checking the link…
        </div>
      ) : info.isError || !info.data ? (
        <div className="space-y-4">
          <FormHeader
            title="This link can't be used"
            description="It may have expired or already been used. Ask an admin for a new one."
          />
          <Button asChild variant="outline" className="w-full">
            <Link to={isAdmin ? "/admin/login" : "/login"}>Back to sign in</Link>
          </Button>
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <FormHeader
            title={isInvite ? "Set up your account" : "Choose a new password"}
            description={
              <>
                {info.data.email}
                {info.data.workspace_name ? ` · ${info.data.workspace_name}` : ""}
              </>
            }
          />
          {isInvite && (
            <TextField
              label="Your name"
              value={name}
              onChange={setName}
              placeholder={info.data.name || "Full name"}
              autoComplete="name"
            />
          )}
          <PasswordField
            label="New password"
            value={password}
            onChange={setPassword}
            showStrength
            autoComplete="new-password"
          />
          <PasswordField
            label="Confirm password"
            value={confirm}
            onChange={setConfirm}
            autoComplete="new-password"
          />
          <PasswordMatch password={password} confirm={confirm} />
          <FormError message={error} />
          <SubmitButton pending={accept.isPending} disabled={!password || !confirm}>
            {isInvite ? "Create account" : "Set password"}
          </SubmitButton>
        </form>
      )}
    </AuthLayout>
  );
}
