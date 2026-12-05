"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useState, type CSSProperties } from "react";

import {
  Empty,
  ErrorBox,
  Field,
  Input,
  Loading,
  PageHeader,
  Select,
  StateBadge,
} from "@/components/app/bits";
import { MemoryInfo } from "@/components/app/memory-dialog";
import { Button } from "@/components/ui/button";
import { query, useApi } from "@/lib/api";
import { makeAxis, makeBars, position, tickLabels, ZOOMS } from "@/lib/bars";
import { day, dayAndTime, setting, span, toMoment, words } from "@/lib/format";
import type { Entity, EntityTimeline, FactNow, Page, Period } from "@/lib/types";
import { cn } from "@/lib/utils";

const COLORS: Record<Period["state"], string> = {
  past: "var(--past)",
  present: "var(--current)",
  future: "var(--planned)",
  disputed: "var(--disputed)",
};

export function TimelineView() {
  const params = useSearchParams();
  const router = useRouter();
  const [search, setSearch] = useState("");
  const [at, setAt] = useState("");
  const [knownAt, setKnownAt] = useState("");
  const [picked, setPicked] = useState<string | null>(null);

  const entities = useApi<Page<Entity>>(`/entities${query({ search, limit: 100 })}`);
  const list = entities.data?.items ?? [];
  const entity = params.get("entity") ?? list[0]?.id ?? null;
  const found = useApi<EntityTimeline>(
    entity &&
      `/entities/${encodeURIComponent(entity)}/timeline${query({ at: toMoment(at), known_at: toMoment(knownAt) })}`,
  );
  // The chosen entity may not be in the list, for example after a search.
  const extra =
    found.data?.entity.id === entity && !list.some((e) => e.id === entity)
      ? found.data.entity
      : null;

  return (
    <>
      <PageHeader title="Timeline">
        What was true when. Move the time to look back, or ask what the system knew back then.
      </PageHeader>
      <div className="mb-8 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Find">
          <Input
            type="search"
            placeholder="Part of a name"
            maxLength={200}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </Field>
        <Field label="About">
          <Select
            value={entity ?? ""}
            onChange={(e) => {
              setPicked(null);
              router.replace(`/timeline?entity=${e.target.value}`);
            }}
          >
            {!entity && <option value="">Nothing yet</option>}
            {extra && <option value={extra.id}>{extra.name}</option>}
            {list.map((e) => (
              <option key={e.id} value={e.id}>
                {e.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="As of (empty: now)">
          <Input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} />
        </Field>
        <Field label="Using what was known by (empty: now)">
          <Input
            type="datetime-local"
            value={knownAt}
            onChange={(e) => setKnownAt(e.target.value)}
          />
        </Field>
      </div>
      {(entities.error || found.error) && (
        <ErrorBox
          error={entities.error ?? found.error}
          retry={() => {
            void entities.mutate();
            void found.mutate();
          }}
        />
      )}
      {!entities.data && !entities.error && <Loading />}
      {entities.data && !entity && (
        <Empty>{search ? "Nothing has that name." : "Nothing is known yet. Teach it in the chat."}</Empty>
      )}
      {entity && <TrueNow entity={entity} />}
      {found.data && !found.error && (
        <Chart data={found.data} at={toMoment(at)} picked={picked} pick={setPicked} />
      )}
    </>
  );
}

/** A profile: what is true now, worked out from the dates. Built by code, not by the LLM. */
function TrueNow({ entity }: { entity: string }) {
  const { data } = useApi<FactNow[]>(`/entities/${encodeURIComponent(entity)}/now`);
  if (!data) return null;
  return (
    <section aria-label="True now" className="mb-8 rounded-xl border p-4">
      <h2 className="mb-3 text-sm font-medium">True now</h2>
      {data.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing is known to be true now.</p>
      ) : (
        <ul className="grid gap-x-8 gap-y-2 text-sm sm:grid-cols-2">
          {data.map((fact) => (
            <li key={fact.memory_id} className="flex min-w-0 items-baseline gap-2">
              <span className="shrink-0 text-muted-foreground">{words(fact.predicate)}</span>
              <span className="truncate font-mono">
                {fact.negated && "not "}
                {fact.value}
              </span>
              {Object.keys(fact.context).length > 0 && (
                <span className="truncate text-xs text-muted-foreground">
                  ({setting(fact.context)})
                </span>
              )}
              {(fact.disputed || fact.certainty === "possible") && (
                <StateBadge state={fact.disputed ? "disputed" : "possible"} />
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Chart(props: {
  data: EntityTimeline;
  at: string | null;
  picked: string | null;
  pick: (id: string | null) => void;
}) {
  const { data, at, picked, pick } = props;
  const [opened] = useState(() => Date.now());
  const now = at ? new Date(at).getTime() : opened;
  const [zoom, setZoom] = useState<number | null>(null);
  const axis = makeAxis(data.timelines, now, zoom);
  const labels = tickLabels(axis, (moment, withTime) => {
    const text = new Date(moment).toISOString();
    return withTime ? dayAndTime(text) : day(text);
  });
  if (data.timelines.length === 0) {
    return <Empty>Nothing was known about {data.entity.name}.</Empty>;
  }
  const line = { left: `${position(axis, now)}%` };
  return (
    <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <div className="min-w-0">
        <div role="group" aria-label="How much time to show" className="mb-2 flex flex-wrap gap-1">
          {ZOOMS.map(([label, value]) => (
            <Button
              key={label}
              size="sm"
              variant={zoom === value ? "secondary" : "ghost"}
              aria-pressed={zoom === value}
              onClick={() => setZoom(value)}
            >
              {label}
            </Button>
          ))}
        </div>
        {data.timelines.map((timeline) => {
          const { bars, rows } = makeBars(timeline.periods, axis);
          const context = setting(timeline.context);
          return (
            <section key={`${timeline.predicate} ${context}`} className="border-t py-4">
              <h2 className="mb-2 text-sm">
                {words(timeline.predicate)}
                {context && <span className="text-muted-foreground"> ({context})</span>}
              </h2>
              <div className="relative" style={{ height: rows * 40 }}>
                <span aria-hidden className="absolute inset-y-0 w-px bg-foreground/60" style={line} />
                {bars.map(({ period, left, width, row, open }, index) => (
                  <button
                    key={`${period.memory_id} ${index}`}
                    type="button"
                    aria-pressed={picked === period.memory_id}
                    title={`${period.negated ? "not " : ""}${period.value}, ${span(period)}`}
                    onClick={() => pick(period.memory_id)}
                    className={cn(
                      "absolute h-8 truncate rounded-md border px-2 text-left font-mono text-xs outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                      open && "rounded-r-none border-r-0",
                      period.state === "disputed" && "border-dashed",
                      picked === period.memory_id && "ring-2 ring-foreground",
                    )}
                    style={
                      {
                        left: `${left}%`,
                        width: `${width}%`,
                        top: row * 40,
                        borderColor: COLORS[period.state],
                        background: `color-mix(in oklch, ${COLORS[period.state]} 22%, transparent)`,
                      } as CSSProperties
                    }
                  >
                    {period.negated && "not "}
                    {period.value}
                    <span className="sr-only">
                      , {span(period)}, {period.state}
                    </span>
                  </button>
                ))}
              </div>
            </section>
          );
        })}
        <div className="relative flex justify-between border-t pt-2 text-xs text-muted-foreground tabular-nums">
          {axis.ticks.map((tick, index) => (
            <span key={tick} className={cn(index % 2 === 1 && "max-sm:hidden")}>
              {labels[index]}
            </span>
          ))}
        </div>
        <p className="mt-3 text-xs text-muted-foreground">
          The line marks {at ? day(at) : "now"}. Green is true then, grey is past, blue is planned,
          red and dashed is disputed. Choose a bar for its origin.
        </p>
      </div>
      <aside aria-label="Chosen fact" className="min-w-0 lg:border-l lg:pl-6">
        {picked ? (
          <>
            <MemoryInfo id={picked} />
            <Button variant="outline" className="mt-4" onClick={() => pick(null)}>
              Close
            </Button>
          </>
        ) : (
          <p className="text-sm text-muted-foreground">No fact chosen.</p>
        )}
      </aside>
    </div>
  );
}
