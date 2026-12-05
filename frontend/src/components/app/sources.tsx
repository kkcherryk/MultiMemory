"use client";

import { useState } from "react";
import { mutate as refresh } from "swr";

import { Empty, ErrorBox, Loading, PageHeader } from "@/components/app/bits";
import { Button } from "@/components/ui/button";
import { send, useApi } from "@/lib/api";
import { percent, words } from "@/lib/format";
import type { Source } from "@/lib/types";

export function Sources() {
  const { data, error, mutate } = useApi<Source[]>("/sources");
  return (
    <>
      <PageHeader title="Sources">
        How far each source is trusted. Drag a bar to change it. A weak source (50% or less)
        cannot overrule a strong one (80% or more), and its status reports start no cascade. A change
        counts for new facts, ranking and alerts. Past decisions stay as they are.
      </PageHeader>
      {error && <ErrorBox error={error} retry={() => void mutate()} />}
      {!data && !error && <Loading />}
      {data?.length === 0 && <Empty>No source yet. Every text that you teach has one.</Empty>}
      {data && data.length > 0 && (
        <ul className="divide-y border-y">
          {data.map((source) => (
            // A new score from the server starts the row afresh.
            <Row key={`${source.id} ${source.trust_score}`} source={source} />
          ))}
        </ul>
      )}
    </>
  );
}

/** What a score does, with the default limits of the engine (RESOLUTION__ in .env). */
export function level(trust: number): string {
  if (trust <= 0.5) return "weak";
  if (trust >= 0.8) return "strong";
  return "normal";
}

function Row({ source }: { source: Source }) {
  const [trust, setTrust] = useState(source.trust_score);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const changed = trust !== source.trust_score;

  async function save() {
    setBusy(true);
    setError(undefined);
    try {
      await send("PATCH", `/sources/${source.id}`, { trust_score: trust });
      await refresh(() => true);
    } catch (problem) {
      setError(problem);
    }
    setBusy(false);
  }

  return (
    <li className="py-4">
      <div className="grid items-center gap-x-6 gap-y-3 sm:grid-cols-[minmax(0,1fr)_14rem_4.5rem_9rem]">
        <div className="min-w-0">
          <p className="truncate">{source.name}</p>
          <p className="text-sm text-muted-foreground">{words(source.type)}</p>
        </div>
        <input
          type="range"
          min={0}
          max={1}
          step={0.05}
          value={trust}
          disabled={busy}
          aria-label={`Trust in ${source.name}`}
          aria-valuetext={percent(trust)}
          onChange={(e) => setTrust(Number(e.target.value))}
          className="h-9 w-full cursor-grab accent-[var(--current)] active:cursor-grabbing"
        />
        <span className="text-right">
          <span className="block font-mono tabular-nums">{percent(trust)}</span>
          <span className="block text-xs text-muted-foreground">{level(trust)}</span>
        </span>
        <span className="flex justify-end gap-2">
          {changed && (
            <>
              <Button
                variant="ghost"
                disabled={busy}
                onClick={() => setTrust(source.trust_score)}
              >
                Undo
              </Button>
              <Button disabled={busy} onClick={() => void save()}>
                Save
              </Button>
            </>
          )}
        </span>
      </div>
      {error !== undefined && (
        <div className="mt-3">
          <ErrorBox error={error} />
        </div>
      )}
    </li>
  );
}
