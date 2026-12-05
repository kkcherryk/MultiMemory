// Where each period of a timeline is drawn. Only types are imported, so `node --test` can run it.
import type { Period, Timeline } from "./types";

export type Axis = { from: number; to: number; ticks: number[] };
export type Bar = { period: Period; left: number; width: number; row: number; open: boolean };

const DAY = 86_400_000;

/** One axis for all relations. With `span`, only that much time before now is shown. */
export function makeAxis(timelines: Timeline[], now: number, span: number | null = null): Axis {
  const moments = timelines.flatMap((t) =>
    t.periods.flatMap((p) => [p.start, p.start_latest, p.end].filter((m) => m !== null)),
  );
  const times = [now, ...moments.map((m) => new Date(m).getTime())];
  const first = span === null ? Math.min(...times) : now - span;
  const last = Math.max(...times);
  const margin = Math.max((last - first) * 0.06, span === null ? DAY : span * 0.02);
  const from = span === null ? first - margin : first;
  const to = last + margin;
  return { from, to, ticks: [0, 1, 2, 3, 4].map((i) => from + ((to - from) * i) / 4) };
}

export const ZOOMS: [string, number | null][] = [
  ["All", null],
  ["1 year", 365 * DAY],
  ["30 days", 30 * DAY],
  ["7 days", 7 * DAY],
  ["1 day", DAY],
];

/** Labels for the ticks: with times when the axis is short, and never the same label twice. */
export function tickLabels(
  axis: Axis,
  format: (moment: number, withTime: boolean) => string,
): string[] {
  const withTime = axis.to - axis.from < 4 * DAY;
  const labels = axis.ticks.map((tick) => format(tick, withTime));
  return labels.map((label, i) => (i > 0 && label === labels[i - 1] ? "" : label));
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
    // What ended before the window begins is not drawn at all.
    .filter((period) => period.end === null || new Date(period.end).getTime() > axis.from)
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
