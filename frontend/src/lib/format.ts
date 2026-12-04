// Text for people. No imports, so `node --test` can run it directly.

export function words(name: string): string {
  return name.replaceAll("_", " ");
}

/** Never more precise than what was said. */
export function day(moment: string, precision?: string | null, timeZone?: string): string {
  const options: Intl.DateTimeFormatOptions = { year: "numeric", timeZone };
  if (precision !== "year") options.month = "short";
  if (precision !== "year" && precision !== "month") options.day = "numeric";
  const text = new Intl.DateTimeFormat("en-GB", options).format(new Date(moment));
  return precision === "week" ? `week of ${text}` : text;
}

export function dayAndTime(moment: string, timeZone?: string): string {
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone,
  }).format(new Date(moment));
}

type Span = {
  start: string;
  precision?: string | null;
  assumed_start: boolean;
  end: string | null;
};

export function span(item: Span, timeZone?: string): string {
  const start = day(item.start, item.precision, timeZone);
  const since = item.assumed_start ? `first recorded ${start}` : `since ${start}`;
  if (item.end === null) return since;
  const end = day(item.end, null, timeZone);
  if (end === day(item.start, null, timeZone) && item.precision !== "day") {
    // Began and ended on one day: only the times tell them apart.
    const time = (moment: string) => clock(moment, timeZone);
    const from = item.assumed_start ? "first recorded" : "from";
    return `${end}, ${from} ${time(item.start)} until ${time(item.end)}`;
  }
  return item.assumed_start ? `${since}, until ${end}` : `${start} to ${end}`;
}

export function clock(moment: string, timeZone?: string): string {
  return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone }).format(
    new Date(moment),
  );
}

export function percent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

export function setting(context: Record<string, string>): string {
  return Object.entries(context)
    .map(([key, value]) => `${words(key)}: ${value}`)
    .join(", ");
}

/** Splits "It uses 3.12 [1]." so that the marks can be buttons. Only known marks count. */
export function splitMarks(text: string, known: number[]): (string | number)[] {
  return text
    .split(/(\[\d+\])/)
    .map((part) => {
      const mark = /^\[(\d+)\]$/.exec(part);
      return mark && known.includes(Number(mark[1])) ? Number(mark[1]) : part;
    })
    .filter((part) => part !== "");
}

/** The time that a person typed into a datetime-local field, as an exact moment. */
export function toMoment(local: string): string | null {
  if (!local) return null;
  const date = new Date(local);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}
