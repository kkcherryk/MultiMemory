import assert from "node:assert/strict";
import { test } from "node:test";

import { makeAxis, makeBars, position, tickLabels } from "./bars.ts";
import { day, setting, span, splitMarks, toMoment } from "./format.ts";
import { ENTITY_SIZE, layout, MEMORY_SIZE } from "./graph-layout.ts";
import { findProblem, hostOf, targetUrl } from "./proxy.ts";
import { clearedCookies, isTokens, safeNext, tokenCookies } from "./session.ts";
import type { Graph, Memory, Period } from "./types.ts";

// --- The proxy ---

function problem(method: string, path: string, headers: Record<string, string> = {}) {
  const all = { host: "localhost:3000", "content-type": "application/json", ...headers };
  return findProblem(method, path.split("/"), new Headers(all))?.code ?? null;
}

test("the dashboard's own requests pass", () => {
  assert.equal(problem("GET", "memories/1"), null);
  assert.equal(problem("POST", "ingest/batch", { "content-type": "text/csv; charset=utf-8" }), null);
  assert.equal(problem("POST", "query", { origin: "http://localhost:3000" }), null);
  assert.equal(problem("PATCH", "sources/1", { host: "127.0.0.1:3000" }), null);
  assert.equal(problem("POST", "memories/1/flag"), null);
  assert.equal(problem("GET", "graph", { "content-type": "" }), null);
});

test("other websites are refused", () => {
  assert.equal(problem("GET", "memories", { host: "evil.example" }), "unknown_host");
  assert.equal(problem("GET", "memories", { host: "localhost.evil.example" }), "unknown_host");
  assert.equal(problem("GET", "memories", { host: "localhost@evil.example" }), "unknown_host");
  assert.equal(problem("GET", "memories", { host: "" }), "unknown_host");
  for (const origin of ["https://evil.example", "http://localhost.evil.example", "null"]) {
    assert.equal(problem("POST", "query", { origin }), "foreign_origin");
  }
});

test("a form of another website is refused", () => {
  for (const type of ["text/plain", "application/x-www-form-urlencoded", ""]) {
    assert.equal(problem("POST", "ingest", { "content-type": type }), "unsupported_media_type");
  }
});

test("only known paths and methods pass", () => {
  for (const [method, path] of [
    ["GET", "docs"],
    ["GET", "openapi.json"],
    ["GET", ""],
    ["GET", "memories/../openapi.json"],
    ["GET", "memories/./x"],
    ["POST", "predicates"],
    ["POST", "sources"],
    ["PATCH", "conflicts"],
    ["DELETE", "memories"],
    ["GET", "constructor"],
  ]) {
    assert.equal(problem(method, path), "not_found", `${method} ${path}`);
  }
});

test("a path part cannot become another path", () => {
  assert.equal(
    targetUrl("http://api", ["memories", "../x?y#z"], "?limit=1"),
    "http://api/memories/..%2Fx%3Fy%23z?limit=1",
  );
  assert.equal(hostOf("no address"), null);
});

// --- Text ---

test("days are not more precise than what was said", () => {
  const moment = "2026-11-14T12:00:00Z";
  assert.equal(day(moment, null, "UTC"), "14 Nov 2026");
  assert.equal(day(moment, "week", "UTC"), "week of 14 Nov 2026");
  assert.equal(day(moment, "month", "UTC"), "Nov 2026");
  assert.equal(day(moment, "year", "UTC"), "2026");
  assert.equal(day("2026-11-14T20:00:00Z", null, "Asia/Kolkata"), "15 Nov 2026");
});

test("an assumed beginning is never called since", () => {
  const item = { start: "2026-11-14T12:00:00Z", assumed_start: false, end: null };
  const end = "2026-11-20T12:00:00Z";
  assert.equal(span(item, "UTC"), "since 14 Nov 2026");
  assert.equal(span({ ...item, end }, "UTC"), "14 Nov 2026 to 20 Nov 2026");
  const assumed = { ...item, assumed_start: true };
  assert.equal(span(assumed, "UTC"), "first recorded 14 Nov 2026");
  assert.equal(span({ ...assumed, end }, "UTC"), "first recorded 14 Nov 2026, until 20 Nov 2026");
  const sameDay = { start: "2026-12-01T09:05:00Z", assumed_start: true, end: "2026-12-01T09:40:00Z" };
  assert.equal(span(sameDay, "UTC"), "1 Dec 2026, first recorded 09:05 until 09:40");
  assert.equal(span({ ...sameDay, assumed_start: false }, "UTC"), "1 Dec 2026, from 09:05 until 09:40");
});

test("only marks of real citations become marks", () => {
  assert.deepEqual(splitMarks("A [1]. B [9] [2].", [1, 2]), ["A ", 1, ". B ", "[9]", " ", 2, "."]);
  assert.deepEqual(splitMarks("", []), []);
});

test("small helpers", () => {
  assert.equal(setting({ setting: "work", time_of_day: "night" }), "setting: work, time of day: night");
  assert.equal(toMoment(""), null);
  assert.equal(toMoment("nonsense"), null);
  assert.match(toMoment("2026-11-14T12:00") ?? "", /^2026-11-1\dT/);
});

// --- Timeline ---

function period(start: string, end: string | null): Period {
  return {
    memory_id: start,
    value: "x",
    negated: false,
    start: `2026-${start}T00:00:00Z`,
    start_latest: `2026-${start}T00:00:00Z`,
    precision: null,
    assumed_start: false,
    end: end && `2026-${end}T00:00:00Z`,
    end_latest: null,
    state: "past",
    current_confidence: 1,
    source: "",
    raw_text: "",
  };
}
const NOW = new Date("2026-03-01T00:00:00Z").getTime();
const axisOf = (...periods: Period[]) =>
  makeAxis([{ predicate: "p", context: {}, periods }], NOW);

test("the axis holds every moment and now", () => {
  const axis = axisOf(period("01-01", "02-01"), period("05-01", null));
  for (const moment of ["2026-01-01", "2026-03-01", "2026-05-01"]) {
    const at = position(axis, new Date(`${moment}T00:00:00Z`).getTime());
    assert.ok(at > 0 && at < 100, moment);
  }
  assert.equal(axis.ticks[0], axis.from);
  assert.equal(axis.ticks[4], axis.to);
  assert.ok(makeAxis([], NOW).to > makeAxis([], NOW).from);
});

test("periods that follow each other share a row, others do not", () => {
  const follow = [period("02-01", null), period("01-01", "02-01")];
  const { bars, rows } = makeBars(follow, axisOf(...follow));
  assert.equal(rows, 1);
  assert.deepEqual(bars.map((b) => b.open), [false, true]);
  assert.ok(Math.abs(bars[1].left + bars[1].width - 100) < 0.01);
  const overlap = [period("01-01", null), period("02-01", null)];
  assert.equal(makeBars(overlap, axisOf(...overlap)).rows, 2);
});

test("a very short period stays visible", () => {
  const short = period("02-01", "02-01");
  assert.ok(makeBars([short], axisOf(short, period("01-01", null))).bars[0].width >= 1.5);
});

// --- Graph ---

function memory(id: string, entity_id: string, predicate: string, valid_from: string): Memory {
  return { id, entity_id, predicate, valid_from } as Memory;
}

function graphOf(entities: string[], memories: Memory[]): Graph {
  const entity = (id: string) => ({ id, name: id, type: "server", retired: false, affected: false });
  return { entities: entities.map(entity), memories, edges: [], truncated: false };
}

test("a history reads from left to right, next to its entity", () => {
  const memories = [memory("new", "a", "p", "2026-02"), memory("old", "a", "p", "2026-01")];
  const { points, first } = layout(graphOf(["a"], memories));
  const [a, old, now] = ["a", "old", "new"].map((id) => points.get(id)!);
  assert.ok(a.x < old.x && old.x < now.x);
  assert.equal(old.y, now.y);
  assert.deepEqual([...first], ["old"]);
});

test("no two boxes of a large graph overlap", () => {
  const entities = Array.from({ length: 30 }, (_, i) => `e${i}`);
  const memories = Array.from({ length: 200 }, (_, i) =>
    memory(`m${i}`, `e${(i * 7) % 23}`, `p${i % 3}`, String(i)),
  );
  const { points } = layout(graphOf(entities, memories));
  assert.equal(points.size, 230);
  const boxes = [...points].map(([id, p]) => ({
    ...p,
    ...(id.startsWith("e") ? ENTITY_SIZE : MEMORY_SIZE),
  }));
  for (const [i, a] of boxes.entries()) {
    for (const b of boxes.slice(i + 1)) {
      const apart =
        a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y;
      assert.ok(apart);
    }
  }
});

test("an empty graph is fine", () => {
  assert.equal(layout(graphOf([], [])).points.size, 0);
});

test("a zoom shows only the chosen time before now", () => {
  const old = period("01-01", "02-01");
  const now = period("02-28", null);
  const axis = makeAxis([{ predicate: "p", context: {}, periods: [old, now] }], NOW, 7 * 86_400_000);
  assert.equal(axis.from, NOW - 7 * 86_400_000);
  const { bars } = makeBars([old, now], axis);
  assert.deepEqual(bars.map((b) => b.period.start), [now.start]); // the old one is outside
  assert.equal(bars[0].left, position(axis, new Date(now.start).getTime()));
});

test("tick labels show times when the axis is short, and never twice the same", () => {
  const short = { from: 0, to: 86_400_000, ticks: [0, 1, 2, 3, 4] };
  assert.deepEqual(tickLabels(short, (m, t) => (t ? `t${m}` : "day")), ["t0", "t1", "t2", "t3", "t4"]);
  const long = { from: 0, to: 100 * 86_400_000, ticks: [0, 1, 2, 3, 4] };
  assert.deepEqual(tickLabels(long, () => "same"), ["same", "", "", "", ""]);
});

// --- The login (S1) ---

test("account paths pass, but tokens never go through the proxy", () => {
  assert.equal(problem("GET", "auth/me"), null);
  assert.equal(problem("POST", "api-keys"), null);
  assert.equal(problem("DELETE", "api-keys/1", { "content-type": "" }), null);
  assert.equal(problem("PATCH", "members/1"), null);
  // Logging in goes through /api/session, which keeps the tokens in cookies.
  for (const path of ["auth/login", "auth/signup", "auth/refresh"]) {
    assert.equal(problem("POST", path), "not_found", path);
  }
  assert.equal(problem("DELETE", "memories/1", { "content-type": "" }), "not_found");
});

test("billing passes, but not the payment provider's webhook", () => {
  assert.equal(problem("GET", "billing"), null);
  assert.equal(problem("POST", "billing/checkout"), null);
  assert.equal(problem("POST", "billing/razorpay/webhook"), "not_found");
});

test("login cookies cannot be read by scripts or sent by other websites", () => {
  const tokens = { access_token: "a", refresh_token: "r", expires_in: 900 };
  const [access, refresh] = tokenCookies(tokens, true);
  for (const cookie of [access, refresh]) {
    assert.equal(cookie.httpOnly, true);
    assert.equal(cookie.sameSite, "strict");
    assert.equal(cookie.secure, true);
  }
  assert.equal(access.maxAge, 870); // gone before the token runs out
  assert.equal(refresh.path, "/api"); // only where it is needed
  assert.equal(refresh.maxAge, 30 * 24 * 3600);
  assert.ok(clearedCookies(false).every((c) => c.maxAge === 0 && c.value === ""));
  assert.ok(isTokens(tokens));
  assert.ok(!isTokens({ access_token: "a" }));
});

test("after login, only pages of this site", () => {
  assert.equal(safeNext("/graph?x=1"), "/graph?x=1");
  for (const bad of [null, "", "https://evil.example", "//evil.example", "/\\evil.example"]) {
    assert.equal(safeNext(bad), "/chat", String(bad));
  }
});
