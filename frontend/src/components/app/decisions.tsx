"use client";

import { useState } from "react";

import { Empty, ErrorBox, Field, Loading, PageHeader, Pager, Select } from "@/components/app/bits";
import { MemoryLink } from "@/components/app/memory-dialog";
import { query, useApi } from "@/lib/api";
import { dayAndTime, words } from "@/lib/format";
import type { Decision, Page } from "@/lib/types";

const LIMIT = 20;
const ACTIONS: Record<string, [string, string]> = {
  REPLACE: ["Replaced", "var(--current)"],
  UPDATE: ["Added detail", "var(--planned)"],
  COEXIST: ["Kept alongside", "var(--current)"],
  MERGE: ["Merged", "var(--merged)"],
  REJECT: ["Rejected", "var(--rejected)"],
  FLAG_FOR_REVIEW: ["Needs review", "var(--disputed)"],
  CASCADE: ["Cascade", "var(--possible)"],
  IMPACT: ["Impact", "var(--possible)"],
};
const METHODS = { rule: "by a rule", llm: "with the LLM judge", human: "by a human" };

export function Decisions() {
  const [action, setAction] = useState("");
  const [method, setMethod] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, error, mutate } = useApi<Page<Decision>>(
    `/decisions${query({ action, method, offset, limit: LIMIT })}`,
  );
  return (
    <>
      <PageHeader title="Decisions">
        Everything the engine or a human decided, and why. Nothing here is ever changed or deleted.
      </PageHeader>
      <div className="mb-6 flex flex-wrap gap-3">
        <Field label="Decision">
          <Select
            value={action}
            onChange={(e) => {
              setAction(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All</option>
            {Object.entries(ACTIONS).map(([key, [name]]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Decided">
          <Select
            value={method}
            onChange={(e) => {
              setMethod(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All</option>
            {Object.entries(METHODS).map(([key, name]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {error && <ErrorBox error={error} retry={() => void mutate()} />}
      {!data && !error && <Loading />}
      {data?.items.length === 0 && (
        <Empty>{action || method ? "No decision matches." : "Nothing has been decided yet."}</Empty>
      )}
      {data && data.items.length > 0 && (
        <ol className="divide-y border-y">
          {data.items.map((decision) => (
            <Row key={decision.id} decision={decision} />
          ))}
        </ol>
      )}
      {data && <Pager {...data} onChange={setOffset} />}
    </>
  );
}

function Row({ decision }: { decision: Decision }) {
  const [name, color] = ACTIONS[decision.action] ?? [words(decision.action), "var(--past)"];
  return (
    <li className="grid gap-x-6 gap-y-1 py-4 sm:grid-cols-[9rem_minmax(0,1fr)]">
      <p className="text-sm font-medium" style={{ color }}>
        {name}
      </p>
      <div className="min-w-0">
        <p className="break-words">{decision.summary}</p>
        <p className="mt-1 text-sm break-words text-muted-foreground">{decision.explanation}</p>
        <p className="mt-2 flex flex-wrap gap-x-4 text-xs text-muted-foreground">
          <span>
            {dayAndTime(decision.created_at)}, {METHODS[decision.method]}
          </span>
          <MemoryLink id={decision.memory_id}>Fact</MemoryLink>
        </p>
        <details className="mt-2 text-xs text-muted-foreground">
          <summary className="cursor-pointer">Signals</summary>
          <pre className="mt-2 max-h-64 overflow-auto rounded-lg border bg-card p-3 font-mono">
            {JSON.stringify(decision.signals, null, 2)}
          </pre>
        </details>
      </div>
    </li>
  );
}
