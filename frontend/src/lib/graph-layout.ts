// Where everything in the graph stands. Only types are imported, so `node --test` can run it.
import type { Graph, GraphEdge, Memory } from "./types";

export const ENTITY_SIZE = { width: 170, height: 60 };
export const MEMORY_SIZE = { width: 200, height: 60 };
const GAP = { x: 96, y: 20, block: 56, column: 140 };
const PER_LINE = 4; // longer histories continue on the next line
const COLUMN_HEIGHT = 900;

export const EDGE_STYLES: Record<string, { color: string; label: string; dashed?: boolean }> = {
  about: { color: "var(--past)", label: "is about" },
  value: { color: "var(--planned)", label: "points to" },
  supersedes: { color: "var(--past)", label: "replaced" },
  refines: { color: "var(--planned)", label: "adds detail to" },
  contradicts: { color: "var(--disputed)", label: "contradicts" },
  duplicate_of: { color: "var(--merged)", label: "duplicate of", dashed: true },
  coexists_with: { color: "var(--current)", label: "coexists with", dashed: true },
  depends_on: { color: "var(--planned)", label: "depends on" },
  affects: { color: "var(--possible)", label: "may affect" },
};

export type Point = { x: number; y: number };

export function edgeId(edge: GraphEdge): string {
  return `${edge.type}:${edge.source}:${edge.target}`;
}

/** One line per relation, oldest first, so a history reads from left to right. */
function linesOf(memories: Memory[]): Memory[][] {
  const rows = new Map<string, Memory[]>();
  const ordered = [...memories].sort(
    (a, b) => a.valid_from.localeCompare(b.valid_from) || a.id.localeCompare(b.id),
  );
  for (const memory of ordered) {
    const row = rows.get(memory.predicate);
    if (row) row.push(memory);
    else rows.set(memory.predicate, [memory]);
  }
  const lines: Memory[][] = [];
  for (const row of rows.values()) {
    for (let i = 0; i < row.length; i += PER_LINE) lines.push(row.slice(i, i + PER_LINE));
  }
  return lines;
}

export type Layout = {
  points: Map<string, Point>;
  first: Set<string>; // memories that stand next to their entity
};

/** Each entity is a block with its memories. Blocks fill columns from top to bottom. */
export function layout(graph: Graph): Layout {
  const points = new Map<string, Point>();
  const first = new Set<string>();
  const step = MEMORY_SIZE.width + GAP.x;
  const lineHeight = MEMORY_SIZE.height + GAP.y;
  let left = 0;
  let top = 0;
  let width = 0;
  for (const entity of graph.entities) {
    const lines = linesOf(graph.memories.filter((m) => m.entity_id === entity.id));
    const height = Math.max(lines.length, 1) * lineHeight;
    if (top > 0 && top + height > COLUMN_HEIGHT) {
      left += width + GAP.column;
      top = 0;
      width = 0;
    }
    points.set(entity.id, { x: left, y: top + (height - lineHeight) / 2 });
    const start = left + ENTITY_SIZE.width + GAP.x;
    width = Math.max(width, ENTITY_SIZE.width);
    lines.forEach((line, row) => {
      first.add(line[0].id);
      line.forEach((memory, i) => {
        points.set(memory.id, { x: start + i * step, y: top + row * lineHeight });
      });
      width = Math.max(width, start - left + line.length * step - GAP.x);
    });
    top += height + GAP.block;
  }
  return { points, first };
}
