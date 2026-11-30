// Where each period of a timeline is drawn. Only types are imported, so `node --test` can run it.
import type { Period, Timeline } from "./types";

export type Axis = { from: number; to: number; ticks: number[] };
export type Bar = { period: Period; left: number; width: number; row: number; open: boolean };

const DAY = 86_400_000;

/** One axis for all relations, so that they can be compared. `now` is always on it. */
export function makeAxis(timelines: Timeline[], now: number): Axis {
  const moments = timelines.flatMap((t) =>
    t.periods.flatMap((p) => [p.start, p.start_latest, p.end].filter((m) => m !== null)),
  );
  const times = [now, ...moments.map((m) => new Date(m).getTime())];
  const first = Math.min(...times);
  const last = Math.max(...times);
  const margin = Math.max((last - first) * 0.06, DAY);
  const from = first - margin;
  const to = last + margin;
  return { from, to, ticks: [0, 1, 2, 3, 4].map((i) => from + ((to - from) * i) / 4) };
}

export function position(axis: Axis, moment: number): number {
  const share = (moment - axis.from) / (axis.to - axis.from);
  return Math.min(100, Math.max(0, share * 100));
}

/** Periods that overlap (likes tea, likes coffee) get rows of their own. */
export function makeBars(periods: Period[], axis: Axis): { bars: Bar[]; rows: number } {
  const ends: number[] = [];
  const bars = [...periods]
    .sort((a, b) => new Date(a.start).getTime() - new Date(b.start).getTime())
    .map((period) => {
      const start = new Date(period.start).getTime();
      const end = period.end === null ? axis.to : new Date(period.end).getTime();
      const left = position(axis, start);
      // A very short period must stay visible and clickable.
      const width = Math.max(position(axis, end) - left, 1.5);
      const free = ends.findIndex((taken) => taken <= left + 0.01);
      const row = free === -1 ? ends.length : free;
      ends[row] = left + width;
      return { period, left, width, row, open: period.end === null };
    });
  return { bars, rows: ends.length };
}
