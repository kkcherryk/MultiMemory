"use client";

import { Check } from "lucide-react";
import { useState } from "react";

import { ErrorBox, Loading, PageHeader } from "@/components/app/bits";
import { currentWorkspace } from "@/components/app/settings";
import { Button } from "@/components/ui/button";
import { send, useApi } from "@/lib/api";
import { day } from "@/lib/format";
import type { Billing as BillingInfo, Me, Plan, Usage } from "@/lib/types";
import { cn } from "@/lib/utils";

const WHAT: Record<Usage["what"], string> = {
  ingests: "Texts taught",
  queries: "Questions asked",
  llm_tokens: "LLM tokens",
  memories: "Stored facts",
  members: "Members",
};

function amount(value: number | null): string {
  return value === null ? "No limit" : value.toLocaleString("en-IN");
}

export function Billing() {
  const { data, error, mutate } = useApi<BillingInfo>("/billing");
  const { data: me } = useApi<Me>("/auth/me");
  const owner = currentWorkspace(me)?.role === "owner";
  return (
    <>
      <PageHeader title="Billing">
        Your plan and how much of it this workspace used this month. Monthly counts start again on
        the 1st.
      </PageHeader>
      {error && <ErrorBox error={error} retry={() => mutate()} />}
      {!data && !error && <Loading />}
      {data && (
        <div className="flex flex-col gap-10">
          <CurrentPlan billing={data} owner={owner} onChange={() => mutate()} />
          <section>
            <h2 className="font-medium">Usage</h2>
            <ul className="mt-3 grid gap-4 sm:grid-cols-2">
              {data.usage.map((usage) => (
                <UsageBar key={usage.what} usage={usage} />
              ))}
            </ul>
          </section>
          <Plans billing={data} owner={owner} />
        </div>
      )}
    </>
  );
}

function CurrentPlan(props: { billing: BillingInfo; owner: boolean; onChange: () => void }) {
  const { billing, owner, onChange } = props;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const paid = billing.plan.name !== "free";
  const ends = billing.current_period_end ? day(billing.current_period_end) : null;
  const cancelling = billing.status === "cancelled";
  async function cancel() {
    if (!window.confirm("Cancel the paid plan? It stays until the end of the paid month.")) return;
    setBusy(true);
    setError(undefined);
    try {
      await send("POST", "/billing/cancel", {});
      onChange();
    } catch (problem) {
      setError(problem);
    }
    setBusy(false);
  }
  return (
    <section>
      <h2 className="font-medium">Plan</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        This workspace is on the <span className="text-foreground">{billing.plan.title}</span> plan
        {paid && ends && (cancelling ? `, until ${ends}` : `, renewing on ${ends}`)}.
        {billing.status === "pending" && " The last payment failed; Razorpay is trying again."}
        {billing.status === "created" && " A payment was started but is not finished yet."}
      </p>
      {paid && owner && !cancelling && billing.payments_enabled && (
        <Button className="mt-3" variant="outline" size="lg" disabled={busy} onClick={cancel}>
          Cancel plan
        </Button>
      )}
      {error !== undefined && (
        <div className="mt-3">
          <ErrorBox error={error} />
        </div>
      )}
    </section>
  );
}

function UsageBar({ usage }: { usage: Usage }) {
  const share = usage.limit ? Math.min(usage.used / usage.limit, 1) : 0;
  const full = share >= 1;
  return (
    <li className="rounded-lg border p-3">
      <div className="flex items-baseline justify-between gap-2 text-sm">
        <span>{WHAT[usage.what]}</span>
        <span className="tabular-nums text-muted-foreground">
          {amount(usage.used)} / {amount(usage.limit)}
          {usage.monthly ? " a month" : ""}
        </span>
      </div>
      <div
        className="mt-2 h-2 overflow-hidden rounded-full bg-muted"
        role="meter"
        aria-label={WHAT[usage.what]}
        aria-valuemin={0}
        aria-valuemax={usage.limit ?? 0}
        aria-valuenow={usage.used}
      >
        <div
          className={cn(
            "h-full rounded-full",
            full ? "bg-destructive" : share > 0.8 ? "bg-amber-500" : "bg-primary",
          )}
          style={{ width: `${share * 100}%` }}
        />
      </div>
      {full && <p className="mt-2 text-xs text-destructive">Limit reached.</p>}
    </li>
  );
}

function Plans({ billing, owner }: { billing: BillingInfo; owner: boolean }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>();
  async function upgrade(plan: Plan) {
    setBusy(plan.name);
    setError(undefined);
    try {
      const { url } = await send<{ url: string }>("POST", "/billing/checkout", { plan: plan.name });
      window.location.assign(url); // Razorpay's own page: card details never reach MultiMemory
    } catch (problem) {
      setError(problem);
      setBusy(null);
    }
  }
  const paying = billing.status === "active" || billing.status === "pending";
  return (
    <section>
      <h2 className="font-medium">Plans</h2>
      {!billing.payments_enabled && (
        <p className="mt-1 text-sm text-muted-foreground">
          Payments are not set up on this server yet, so every workspace has the free plan.
        </p>
      )}
      {billing.payments_enabled && !owner && (
        <p className="mt-1 text-sm text-muted-foreground">Only an owner can change the plan.</p>
      )}
      <ul className="mt-3 grid gap-4 md:grid-cols-3">
        {billing.plans.map((plan) => {
          const current = plan.name === billing.plan.name;
          return (
            <li
              key={plan.name}
              className={cn("flex flex-col rounded-lg border p-4", current && "border-primary")}
            >
              <div className="flex items-baseline justify-between">
                <h3 className="font-medium">{plan.title}</h3>
                <span className="text-sm">
                  {plan.price_inr === 0 ? "Free" : `₹${amount(plan.price_inr)} / month`}
                </span>
              </div>
              <ul className="mt-3 flex-1 space-y-1 text-sm text-muted-foreground">
                <li>{amount(plan.ingests)} texts taught a month</li>
                <li>{amount(plan.queries)} questions a month</li>
                <li>{amount(plan.memories)} stored facts</li>
                <li>{amount(plan.members)} members</li>
                <li>{plan.per_minute} requests a minute</li>
              </ul>
              {current ? (
                <p className="mt-4 flex items-center gap-1 text-sm text-primary">
                  <Check aria-hidden className="size-4" /> Current plan
                </p>
              ) : (
                plan.name !== "free" &&
                billing.payments_enabled &&
                owner &&
                !paying && (
                  <Button
                    className="mt-4"
                    size="lg"
                    disabled={busy !== null}
                    onClick={() => upgrade(plan)}
                  >
                    {busy === plan.name ? "Opening Razorpay…" : `Choose ${plan.title}`}
                  </Button>
                )
              )}
            </li>
          );
        })}
      </ul>
      {error !== undefined && (
        <div className="mt-3">
          <ErrorBox error={error} />
        </div>
      )}
    </section>
  );
}
