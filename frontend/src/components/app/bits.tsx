"use client";

import { AlertTriangle, Loader2 } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { day, percent, setting, words } from "@/lib/format";
import type { Memory, State } from "@/lib/types";
import { cn } from "@/lib/utils";

export function PageHeader({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <header className="mb-6">
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      {children && <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{children}</p>}
    </header>
  );
}

export function PageBody({ className, ...props }: ComponentProps<"div">) {
  return <div className={cn("mx-auto w-full max-w-5xl px-4 py-8 md:px-8", className)} {...props} />;
}

const STATES: Record<State, string> = {
  current: "true now",
  possible: "possibly true",
  past: "past",
  planned: "planned",
  disputed: "disputed",
  rejected: "rejected",
  merged: "merged",
};

/** Colour and word together, so nobody depends on seeing the colour. */
export function StateBadge({ state }: { state: State }) {
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs whitespace-nowrap"
      style={{ borderColor: `color-mix(in oklch, var(--${state}) 45%, transparent)` }}
    >
      <span
        aria-hidden
        className="size-1.5 rounded-full"
        style={{ background: `var(--${state})` }}
      />
      {STATES[state]}
    </span>
  );
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return (
    <p role="status" className="flex items-center gap-2 py-6 text-sm text-muted-foreground">
      <Loader2 aria-hidden className="size-4 animate-spin motion-reduce:animate-none" /> {what}...
    </p>
  );
}

export function ErrorBox({ error, retry }: { error: unknown; retry?: () => void }) {
  const known = error instanceof ApiError ? error : null;
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm"
    >
      <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0 text-destructive" />
      <div className="min-w-0 flex-1">
        <p>{known?.message ?? "Something went wrong."}</p>
        {known && known.details.length > 0 && (
          <ul className="mt-1 list-disc pl-4 text-muted-foreground">
            {known.details.map((detail) => (
              <li key={detail}>{detail}</li>
            ))}
          </ul>
        )}
      </div>
      {retry && (
        <Button variant="outline" size="sm" onClick={retry}>
          Try again
        </Button>
      )}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-xl border border-dashed p-10 text-center text-sm text-muted-foreground">
      {children}
    </div>
  );
}

const FIELD =
  "rounded-lg border border-input bg-input/30 px-2.5 text-sm outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50";

export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input className={cn(FIELD, "h-9 min-w-0", className)} {...props} />;
}

export function Select({ className, ...props }: ComponentProps<"select">) {
  return <select className={cn(FIELD, "h-9 min-w-0 bg-background", className)} {...props} />;
}

export function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  return <textarea className={cn(FIELD, "resize-none py-2", className)} {...props} />;
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-xs text-muted-foreground">
      {label}
      {children}
    </label>
  );
}

export function Pager(props: {
  total: number;
  limit: number;
  offset: number;
  onChange: (offset: number) => void;
}) {
  const { total, limit, offset, onChange } = props;
  if (total <= limit && offset === 0) return null;
  return (
    <nav aria-label="Pages" className="mt-4 flex items-center justify-between text-sm">
      <span className="text-muted-foreground">
        {total === 0 ? 0 : offset + 1} to {Math.min(offset + limit, total)} of {total}
      </span>
      <span className="flex gap-2">
        <Button
          variant="outline"
          disabled={offset === 0}
          onClick={() => onChange(Math.max(0, offset - limit))}
        >
          Newer
        </Button>
        <Button
          variant="outline"
          disabled={offset + limit >= total}
          onClick={() => onChange(offset + limit)}
        >
          Older
        </Button>
      </span>
    </nav>
  );
}

export function FactLine({ memory }: { memory: Memory }) {
  return (
    <span>
      {memory.entity} {memory.negated && <strong>not </strong>}
      <span className="text-muted-foreground">{words(memory.predicate)}</span>{" "}
      <span className="font-mono font-medium">{memory.value}</span>
    </span>
  );
}

/** Where a fact comes from and since when: its provenance. */
export function Provenance({ memory }: { memory: Memory }) {
  const context = setting(memory.context);
  const rows: [string, ReactNode][] = [
    [
      memory.assumed_start ? "First recorded" : "Began",
      day(memory.valid_from, memory.precision),
    ],
    ["Ended", memory.valid_to ? day(memory.valid_to) : "not known to have ended"],
    ["Source", `${memory.source.name} (${words(memory.source.type)})`],
    ["Trust in source", percent(memory.source.trust_score)],
    ["Confidence", percent(memory.confidence)],
  ];
  if (context) rows.unshift(["Only for", context]);
  return (
    <>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        {rows.map(([name, value]) => (
          <div key={name} className="contents">
            <dt className="text-muted-foreground">{name}</dt>
            <dd className="min-w-0 break-words">{value}</dd>
          </div>
        ))}
      </dl>
      <blockquote className="mt-3 border-l-2 pl-3 text-sm break-words text-muted-foreground">
        {memory.raw_text}
      </blockquote>
    </>
  );
}
