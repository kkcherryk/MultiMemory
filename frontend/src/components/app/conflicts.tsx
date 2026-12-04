"use client";

import { useId, useState } from "react";
import { mutate as refresh } from "swr";

import {
  Empty,
  ErrorBox,
  FactLine,
  Field,
  Input,
  Loading,
  PageHeader,
  Pager,
  Provenance,
  Select,
  StateBadge,
} from "@/components/app/bits";
import { Button } from "@/components/ui/button";
import { send, useApi } from "@/lib/api";
import type { Conflict, Page } from "@/lib/types";
import { cn } from "@/lib/utils";

const LIMIT = 10;
const ANSWERS = [
  ["replace", "It changed", "The old fact becomes history, the new one is current."],
  ["correct", "The old one was never true", "The old fact is rejected, the new one counts."],
  ["older", "The new text is about earlier", "The new fact becomes history."],
  ["reject", "The new one is wrong", "The new fact is rejected, nothing else changes."],
  ["keep_both", "Both are true", "Both stay."],
  ["same", "They say the same", "The new fact is merged into the old one."],
] as const;
// For a fact that a human flagged with "This is wrong".
const FLAG_ANSWERS = [
  ["reject", "It is wrong", "The fact is rejected and kept only for the record."],
  ["restore", "It was right after all", "The fact is as it was before the flag."],
] as const;
type Answer = (typeof ANSWERS)[number][0] | (typeof FLAG_ANSWERS)[number][0];

export function Conflicts() {
  const [offset, setOffset] = useState(0);
  const [done, setDone] = useState("");
  const { data, error, mutate } = useApi<Page<Conflict>>(
    `/conflicts?limit=${LIMIT}&offset=${offset}`,
  );
  return (
    <>
      <PageHeader title="Conflicts">
        Facts that the engine could not settle alone. Your answer becomes a decision in the log.
      </PageHeader>
      <p role="status" className={cn("text-sm text-current-state", done && "mb-4")}>
        {done}
      </p>
      {error && <ErrorBox error={error} retry={() => void mutate()} />}
      {!data && !error && <Loading />}
      {data?.items.length === 0 && <Empty>Nothing is waiting for you.</Empty>}
      <ol className="flex flex-col gap-8">
        {data?.items.map((conflict) => (
          <li key={conflict.memory.id}>
            <Case
              // New facts mean a new question, so an old answer must not be kept.
              key={conflict.version}
              conflict={conflict}
              onDone={(message) => {
                setDone(message);
                if (data.items.length === 1) setOffset(Math.max(0, offset - LIMIT));
                void refresh(() => true);
              }}
              onChanged={() => void mutate()}
            />
          </li>
        ))}
      </ol>
      {data && <Pager {...data} onChange={setOffset} />}
    </>
  );
}

function Case(props: {
  conflict: Conflict;
  onDone: (message: string) => void;
  onChanged: () => void;
}) {
  const { conflict, onDone, onChanged } = props;
  const { memory, existing } = conflict;
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [reason, setReason] = useState("");
  const [same, setSame] = useState(existing[0]?.id ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const name = useId();

  async function submit() {
    if (!answer || !reason.trim() || busy) return;
    setBusy(true);
    setError(undefined);
    try {
      await send("POST", `/conflicts/${memory.id}/resolve`, {
        answer,
        reason: reason.trim(),
        version: conflict.version,
        ...(answer === "same" && same && { same_as: same }),
      });
      onDone(`Saved your answer about ${memory.entity}.`);
    } catch (problem) {
      setError(problem);
    }
    setBusy(false);
  }

  return (
    <article className="rounded-xl border p-5">
      <p className="text-sm text-muted-foreground">{conflict.explanation}</p>
      <div className="mt-5 grid gap-6 md:grid-cols-2">
        <section className="min-w-0">
          <h2 className="mb-2 text-sm font-medium text-disputed-state">
            {conflict.flagged ? "Flagged as wrong" : "New, disputed"}
          </h2>
          <p className="mb-3 text-lg break-words">
            <FactLine memory={memory} />
          </p>
          <Provenance memory={memory} />
        </section>
        <section className="min-w-0 md:border-l md:pl-6">
          <h2 className="mb-2 text-sm font-medium">Already known</h2>
          {existing.length === 0 && (
            <p className="text-sm text-muted-foreground">
              What it contradicted no longer counts.
            </p>
          )}
          {existing.map((old) => (
            <div key={old.id} className="mb-5">
              <div className="mb-3 flex flex-col items-start gap-2">
                <p className="text-lg break-words">
                  <FactLine memory={old} />
                </p>
                <StateBadge state={old.state} />
              </div>
              <Provenance memory={old} />
            </div>
          ))}
        </section>
      </div>
      <form
        className="mt-6 border-t pt-5"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <fieldset disabled={busy}>
          <legend className="mb-3 text-sm font-medium">What is right?</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {(conflict.flagged ? FLAG_ANSWERS : ANSWERS).map(([value, label, effect]) => (
              <label
                key={value}
                className={cn(
                  "flex cursor-pointer items-start gap-3 rounded-lg border p-3 has-focus-visible:ring-3 has-focus-visible:ring-ring/50",
                  answer === value && "border-foreground bg-secondary",
                )}
              >
                <input
                  type="radio"
                  name={name}
                  className="mt-1 accent-foreground"
                  checked={answer === value}
                  onChange={() => setAnswer(value)}
                />
                <span>
                  <span className="block text-sm font-medium">{label}</span>
                  <span className="block text-xs text-muted-foreground">{effect}</span>
                </span>
              </label>
            ))}
          </div>
          {answer === "same" && existing.length > 1 && (
            <div className="mt-3">
              <Field label="Same as">
                <Select value={same} onChange={(e) => setSame(e.target.value)}>
                  {existing.map((old) => (
                    <option key={old.id} value={old.id}>
                      {old.value}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
          )}
          <div className="mt-4 flex flex-wrap items-end gap-3">
            <div className="min-w-0 flex-1 basis-60">
              <Field label="Why (kept in the decision log)">
                <Input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
              </Field>
            </div>
            <Button type="submit" size="lg" disabled={!answer || !reason.trim()}>
              {busy ? "Saving..." : "Save answer"}
            </Button>
          </div>
        </fieldset>
        {error !== undefined && (
          <div className="mt-4">
            <ErrorBox error={error} retry={onChanged} />
          </div>
        )}
      </form>
    </article>
  );
}
