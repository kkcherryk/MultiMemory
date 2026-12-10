"use client";

import { GitFork } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorBox, Field, Input } from "@/components/app/bits";
import { Button } from "@/components/ui/button";
import { chooseWorkspace, session } from "@/lib/api";
import { safeNext } from "@/lib/session";

export function LoginForm() {
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  // "Start free" on the landing page links to /login?mode=signup.
  const [mode, setMode] = useState<"login" | "signup">(
    params.get("mode") === "signup" ? "signup" : "login",
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const body: Record<string, string> = {
      email: String(form.get("email") ?? ""),
      password: String(form.get("password") ?? ""),
    };
    if (mode === "signup") {
      body.name = String(form.get("name") ?? "");
      const workspace = String(form.get("workspace") ?? "").trim();
      if (workspace) body.workspace_name = workspace;
    }
    setBusy(true);
    setError(undefined);
    try {
      await session(mode, body);
      chooseWorkspace(null); // start in your own workspace
      // A full load, so every page starts afresh with the new login.
      window.location.assign(next);
    } catch (problem) {
      setError(problem);
      setBusy(false);
    }
  }

  const signup = mode === "signup";
  return (
    <div className="w-full max-w-sm">
      <div className="mb-8 flex items-center gap-2 font-semibold">
        <GitFork aria-hidden className="size-5 text-current-state" />
        MultiMemory
      </div>
      <h1 className="text-2xl font-semibold tracking-tight">
        {signup ? "Create your account" : "Log in"}
      </h1>
      <p className="mt-1 text-sm text-muted-foreground">
        {signup
          ? "You get a private workspace. Nobody else sees its memories unless you add them."
          : "Your memories are private to your workspaces."}
      </p>
      <form onSubmit={(e) => void submit(e)} className="mt-6 flex flex-col gap-4">
        {signup && (
          <Field label="Your name">
            <Input name="name" required maxLength={100} autoComplete="name" />
          </Field>
        )}
        <Field label="Email">
          <Input name="email" type="email" required maxLength={254} autoComplete="email" />
        </Field>
        <Field label={signup ? "Password (10 characters or more)" : "Password"}>
          <Input
            name="password"
            type="password"
            required
            minLength={signup ? 10 : 1}
            maxLength={128}
            autoComplete={signup ? "new-password" : "current-password"}
          />
        </Field>
        {signup && (
          <Field label="Workspace name (empty: My workspace)">
            <Input name="workspace" maxLength={100} />
          </Field>
        )}
        {error !== undefined && <ErrorBox error={error} />}
        <Button type="submit" size="lg" disabled={busy}>
          {busy ? "One moment..." : signup ? "Create account" : "Log in"}
        </Button>
      </form>
      <p className="mt-6 text-sm text-muted-foreground">
        {signup ? "Already have an account?" : "New here?"}{" "}
        <button
          type="button"
          className="text-foreground underline underline-offset-4"
          onClick={() => {
            setMode(signup ? "login" : "signup");
            setError(undefined);
          }}
        >
          {signup ? "Log in" : "Create an account"}
        </button>
      </p>
    </div>
  );
}
