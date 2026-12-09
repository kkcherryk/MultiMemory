"use client";

import { Check, Copy } from "lucide-react";
import { useState, type FormEvent } from "react";

import { Empty, ErrorBox, Field, Input, Loading, PageHeader, Select } from "@/components/app/bits";
import { Button } from "@/components/ui/button";
import { chooseWorkspace, chosenWorkspace, remove, send, useApi } from "@/lib/api";
import { day } from "@/lib/format";
import type { ApiKey, Me, Member, NewApiKey, Role, WorkspaceInfo } from "@/lib/types";

/** The workspace the dashboard is in: the chosen one, or the first, as the API does. */
export function currentWorkspace(me: Me | undefined): WorkspaceInfo | undefined {
  const chosen = chosenWorkspace();
  return me?.workspaces.find((w) => w.id === chosen) ?? me?.workspaces[0];
}

export function Settings() {
  const { data: me, error } = useApi<Me>("/auth/me");
  const here = currentWorkspace(me);
  const manager = here?.role === "owner" || here?.role === "admin";
  return (
    <>
      <PageHeader title="Settings">
        Who can use this workspace, and the API keys that programs such as AI agents use.
      </PageHeader>
      {error && <ErrorBox error={error} />}
      {!me && !error && <Loading />}
      {me && here && (
        <div className="flex flex-col gap-10">
          <section>
            <h2 className="font-medium">Workspace</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              {here.name}. You are {here.role === "admin" ? "an admin" : `the ${here.role}`}
              {here.role === "member" ? " (a member)" : ""}. Signed in as {me.user.email}.
            </p>
            <NewWorkspaceForm />
          </section>
          <Members manager={manager} me={me} />
          {manager ? (
            <Keys />
          ) : (
            <section>
              <h2 className="font-medium">API keys</h2>
              <p className="mt-1 text-sm text-muted-foreground">
                Only owners and admins can make API keys.
              </p>
            </section>
          )}
        </div>
      )}
    </>
  );
}

function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  async function run(work: () => Promise<unknown>) {
    setBusy(true);
    setError(undefined);
    try {
      await work();
    } catch (problem) {
      setError(problem);
    }
    setBusy(false);
  }
  return { busy, error, run };
}

function NewWorkspaceForm() {
  const { busy, error, run } = useAction();
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = String(new FormData(event.currentTarget).get("name") ?? "").trim();
    await run(async () => {
      const made = await send<WorkspaceInfo>("POST", "/workspaces", { name });
      chooseWorkspace(made.id);
      window.location.reload();
    });
  }
  return (
    <form onSubmit={(e) => void submit(e)} className="mt-4 flex flex-wrap items-end gap-3">
      <Field label="New workspace">
        <Input name="name" required maxLength={100} placeholder="Name" />
      </Field>
      <Button type="submit" variant="outline" size="lg" disabled={busy}>
        Create
      </Button>
      {error !== undefined && <ErrorBox error={error} />}
    </form>
  );
}

const ROLES: Role[] = ["member", "admin", "owner"];

function Members({ manager, me }: { manager: boolean; me: Me }) {
  const { data, error, mutate } = useApi<Member[]>("/members");
  const action = useAction();

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const target = event.currentTarget;
    await action.run(async () => {
      await send("POST", "/members", { email: form.get("email"), role: form.get("role") });
      target.reset();
      await mutate();
    });
  }

  return (
    <section>
      <h2 className="font-medium">Members</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        Members read and teach. Admins also manage members, keys and trust. Only owners make
        owners.
      </p>
      {error && <ErrorBox error={error} />}
      {data && (
        <ul className="mt-4 divide-y border-y">
          {data.map((member) => (
            <li key={member.user_id} className="flex flex-wrap items-center gap-3 py-3">
              <div className="min-w-0 flex-1">
                <p className="truncate">{member.name}</p>
                <p className="truncate text-sm text-muted-foreground">{member.email}</p>
              </div>
              {manager ? (
                <Select
                  aria-label={`Role of ${member.name}`}
                  value={member.role}
                  disabled={action.busy}
                  onChange={(e) =>
                    void action.run(async () => {
                      await send("PATCH", `/members/${member.user_id}`, { role: e.target.value });
                      await mutate();
                    })
                  }
                >
                  {ROLES.map((role) => (
                    <option key={role}>{role}</option>
                  ))}
                </Select>
              ) : (
                <span className="text-sm text-muted-foreground">{member.role}</span>
              )}
              {(manager || member.user_id === me.user.id) && (
                <Button
                  variant="ghost"
                  disabled={action.busy}
                  onClick={() =>
                    void action.run(async () => {
                      await remove(`/members/${member.user_id}`);
                      if (member.user_id === me.user.id) {
                        chooseWorkspace(null);
                        // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- a full load on purpose: it forgets the old login's data
                        window.location.href = "/settings"; // a full load: this workspace is gone
                      } else await mutate();
                    })
                  }
                >
                  {member.user_id === me.user.id ? "Leave" : "Remove"}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {manager && (
        <form onSubmit={(e) => void add(e)} className="mt-4 flex flex-wrap items-end gap-3">
          <Field label="Add someone who has an account">
            <Input name="email" type="email" required placeholder="Email" />
          </Field>
          <Field label="Role">
            <Select name="role" defaultValue="member">
              {ROLES.map((role) => (
                <option key={role}>{role}</option>
              ))}
            </Select>
          </Field>
          <Button type="submit" variant="outline" size="lg" disabled={action.busy}>
            Add
          </Button>
        </form>
      )}
      {action.error !== undefined && (
        <div className="mt-3">
          <ErrorBox error={action.error} />
        </div>
      )}
    </section>
  );
}

function Keys() {
  const { data, error, mutate } = useApi<ApiKey[]>("/api-keys");
  const action = useAction();
  const [made, setMade] = useState<NewApiKey | null>(null);
  const [copied, setCopied] = useState(false);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const target = event.currentTarget;
    await action.run(async () => {
      const key = await send<NewApiKey>("POST", "/api-keys", {
        name: form.get("name"),
        scope: form.get("scope"),
      });
      setMade(key);
      setCopied(false);
      target.reset();
      await mutate();
    });
  }

  return (
    <section>
      <h2 className="font-medium">API keys</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        For the MCP server, scripts and your own apps: set MULTIMEMORY_API_KEY. A read key can ask
        but not teach. A key is shown once, when it is made.
      </p>
      {made && (
        <div className="mt-4 rounded-lg border border-current-state/40 p-3 text-sm">
          <p>Copy this key now. It will not be shown again.</p>
          <div className="mt-2 flex items-center gap-2">
            <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1 font-mono">
              {made.key}
            </code>
            <Button
              variant="outline"
              aria-label="Copy the key"
              onClick={() =>
                void navigator.clipboard.writeText(made.key).then(() => setCopied(true))
              }
            >
              {copied ? <Check aria-hidden /> : <Copy aria-hidden />}
              {copied ? "Copied" : "Copy"}
            </Button>
          </div>
        </div>
      )}
      <form onSubmit={(e) => void create(e)} className="mt-4 flex flex-wrap items-end gap-3">
        <Field label="Name">
          <Input name="name" required maxLength={100} placeholder="For example: my agent" />
        </Field>
        <Field label="Can">
          <Select name="scope" defaultValue="write">
            <option value="write">read and teach</option>
            <option value="read">only read</option>
          </Select>
        </Field>
        <Button type="submit" variant="outline" size="lg" disabled={action.busy}>
          Make a key
        </Button>
      </form>
      {error && <ErrorBox error={error} />}
      {data?.length === 0 && (
        <div className="mt-4">
          <Empty>No API key yet.</Empty>
        </div>
      )}
      {data && data.length > 0 && (
        <ul className="mt-4 divide-y border-y">
          {data.map((key) => (
            <li key={key.id} className="flex flex-wrap items-center gap-3 py-3">
              <div className="min-w-0 flex-1">
                <p className="truncate">
                  {key.name}{" "}
                  <span className="font-mono text-sm text-muted-foreground">{key.prefix}…</span>
                </p>
                <p className="text-sm text-muted-foreground">
                  {key.scope === "read" ? "only read" : "read and teach"} · made{" "}
                  {day(key.created_at)} ·{" "}
                  {key.last_used_at ? `last used ${day(key.last_used_at)}` : "never used"}
                </p>
              </div>
              {key.revoked_at ? (
                <span className="text-sm text-muted-foreground">revoked</span>
              ) : (
                <Button
                  variant="destructive"
                  disabled={action.busy}
                  onClick={() =>
                    void action.run(async () => {
                      await remove(`/api-keys/${key.id}`);
                      await mutate();
                    })
                  }
                >
                  Revoke
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {action.error !== undefined && (
        <div className="mt-3">
          <ErrorBox error={action.error} />
        </div>
      )}
    </section>
  );
}
