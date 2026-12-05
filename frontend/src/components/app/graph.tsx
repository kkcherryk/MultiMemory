"use client";

import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { X } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";

import { Empty, ErrorBox, Field, Loading, Select, StateBadge } from "@/components/app/bits";
import { MemoryInfo } from "@/components/app/memory-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import { query, useApi } from "@/lib/api";
import { setting, words } from "@/lib/format";
import { EDGE_STYLES, edgeId, ENTITY_SIZE, layout, MEMORY_SIZE, type Point } from "@/lib/graph-layout";
import type { Entity, Graph, GraphEntity, Memory, Page } from "@/lib/types";
import { cn } from "@/lib/utils";

type EntityNode = Node<{ entity: GraphEntity }, "entity">;
type MemoryNode = Node<{ memory: Memory }, "memory">;
type AnyNode = EntityNode | MemoryNode;
type Picked = { kind: "entity" | "memory"; id: string };

const FIT = { padding: "24px", maxZoom: 1.1 } as const;
const STATES = ["current", "possible", "planned", "past", "disputed", "rejected", "merged"] as const;
const STATUSES = ["active", "historical", "disputed", "rejected", "merged"];

const SIDES = [
  { id: "left", position: Position.Left },
  { id: "right", position: Position.Right },
  { id: "top", position: Position.Top },
  { id: "bottom", position: Position.Bottom },
];

/** The sides of two boxes that face each other, so a line does not run through its own box. */
function facing(from: Point, to: Point): [string, string] {
  if (Math.abs(to.x - from.x) > MEMORY_SIZE.width / 2) {
    return to.x > from.x ? ["right", "left"] : ["left", "right"];
  }
  return to.y > from.y ? ["bottom", "top"] : ["top", "bottom"];
}

function Handles() {
  return (
    <>
      {SIDES.map(({ id, position }) => (
        <span key={id}>
          <Handle id={`to-${id}`} type="target" position={position} className="opacity-0" />
          <Handle id={`from-${id}`} type="source" position={position} className="opacity-0" />
        </span>
      ))}
    </>
  );
}

function EntityBox({ data: { entity }, selected }: NodeProps<EntityNode>) {
  return (
    <div
      style={ENTITY_SIZE}
      className={cn(
        "flex flex-col justify-center rounded-full border-2 bg-secondary px-5",
        entity.retired ? "border-dashed border-past-state opacity-60" : "border-foreground/50",
        entity.affected && "border-possible-state",
        selected && "ring-2 ring-foreground",
      )}
    >
      <Handles />
      <span className="truncate text-sm font-semibold">{entity.name}</span>
      <span className="truncate text-[11px] text-muted-foreground">
        {entity.retired ? "retired" : entity.affected ? "may be affected" : entity.type}
      </span>
    </div>
  );
}

/** Bright is true now, grey is past, red is disputed, dotted is rejected. */
function MemoryBox({ data: { memory }, selected }: NodeProps<MemoryNode>) {
  const color = `var(--${memory.state})`;
  const faint = ["past", "rejected", "merged"].includes(memory.state);
  return (
    <div
      className={cn(
        "flex flex-col justify-center rounded-lg border bg-card px-3",
        memory.state === "rejected" && "border-2 border-dotted",
        memory.state === "merged" && "border-dashed",
        faint && "opacity-60",
        selected && "ring-2 ring-foreground",
      )}
      style={{ ...MEMORY_SIZE, borderColor: color, borderLeftWidth: faint ? undefined : 4 }}
    >
      <Handles />
      <span className="truncate text-[11px] text-muted-foreground">
        {words(memory.predicate)}
        {Object.keys(memory.context).length > 0 && ` (${setting(memory.context)})`}
      </span>
      <span className="truncate font-mono text-sm">
        {memory.negated && "not "}
        {memory.value}
      </span>
      <span className="sr-only">{memory.state}</span>
    </div>
  );
}

const NODE_TYPES = { entity: EntityBox, memory: MemoryBox };

function toFlow(graph: Graph, hidden: Set<string>): { nodes: AnyNode[]; edges: Edge[] } {
  const { points, first } = layout(graph);
  const at = (id: string) => points.get(id) ?? { x: 0, y: 0 };
  return {
    nodes: [
      ...graph.entities.map(
        (entity): EntityNode => ({
          id: entity.id,
          type: "entity",
          position: at(entity.id),
          ...ENTITY_SIZE,
          data: { entity },
          ariaLabel: `${entity.name}, ${entity.type}`,
        }),
      ),
      ...graph.memories.map(
        (memory): MemoryNode => ({
          id: memory.id,
          type: "memory",
          position: at(memory.id),
          ...MEMORY_SIZE,
          data: { memory },
          ariaLabel: `${memory.entity} ${memory.negated ? "not " : ""}${words(memory.predicate)} ${memory.value}, ${memory.state}`,
        }),
      ),
    ],
    edges: graph.edges
      .filter((edge) => !hidden.has(edge.type))
      // The rest of a line stands behind its first box, so only that one is joined to the entity.
      .filter((edge) => edge.type !== "about" || first.has(edge.source))
      .map((edge) => {
        const style = EDGE_STYLES[edge.type] ?? { color: "var(--border)", label: edge.type };
        const about = edge.type === "about";
        const [from, to] = about ? [edge.target, edge.source] : [edge.source, edge.target];
        const [out, into] = facing(at(from), at(to));
        return {
          id: edgeId(edge),
          source: from,
          target: to,
          sourceHandle: `from-${out}`,
          targetHandle: `to-${into}`,
          label: about ? undefined : style.label,
          labelStyle: { fill: "var(--foreground)", fontSize: 10 },
          labelBgStyle: { fill: "var(--background)" },
          style: {
            stroke: style.color,
            strokeWidth: about ? 1 : 2,
            strokeDasharray: style.dashed ? "5 4" : undefined,
          },
          markerEnd: about ? undefined : { type: MarkerType.ArrowClosed, color: style.color },
        };
      }),
  };
}

export function GraphView() {
  const [entity, setEntity] = useState("");
  const [status, setStatus] = useState("");
  // Each row already stands beside its thing, so these lines only add clutter. They can be shown.
  const [hidden, setHidden] = useState<Set<string>>(new Set(["about"]));
  const [picked, setPicked] = useState<Picked | null>(null);
  const entities = useApi<Page<Entity>>("/entities?limit=100");
  const { data, error, mutate } = useApi<Graph>(`/graph${query({ entity_id: entity, status })}`);
  const flow = useMemo(() => (data ? toFlow(data, hidden) : null), [data, hidden]);
  const kinds = useMemo(() => [...new Set(data?.edges.map((e) => e.type) ?? [])].sort(), [data]);
  const nodes = useMemo(
    () => flow?.nodes.map((n) => ({ ...n, selected: n.id === picked?.id })) ?? [],
    [flow, picked],
  );
  const pickedEntity =
    picked?.kind === "entity" ? data?.entities.find((e) => e.id === picked.id) : undefined;

  return (
    <div className="flex h-[calc(100dvh-4rem)] flex-col md:h-dvh">
      <div className="flex flex-wrap items-end gap-x-4 gap-y-3 border-b px-4 py-3 md:px-6">
        <h1 className="mr-auto text-xl font-semibold tracking-tight">Memory graph</h1>
        <Field label="Around">
          <Select value={entity} onChange={(e) => setEntity(e.target.value)}>
            <option value="">Everything</option>
            {entities.data?.items.map((e) => (
              <option key={e.id} value={e.id}>
                {e.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Stored as">
          <Select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Any status</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {kinds.length > 0 && (
        <fieldset className="flex min-w-0 gap-x-4 gap-y-1 overflow-x-auto border-b px-4 py-2 text-xs md:px-6">
          <legend className="sr-only">Which lines to show</legend>
          {kinds.map((kind) => (
            <label key={kind} className="flex shrink-0 cursor-pointer items-center gap-1.5 py-1">
              <input
                type="checkbox"
                className="accent-foreground"
                checked={!hidden.has(kind)}
                onChange={() => {
                  const next = new Set(hidden);
                  if (!next.delete(kind)) next.add(kind);
                  setHidden(next);
                }}
              />
              <span
                aria-hidden
                className="w-4 border-t-2"
                style={{
                  borderColor: EDGE_STYLES[kind]?.color,
                  borderStyle: EDGE_STYLES[kind]?.dashed ? "dashed" : "solid",
                }}
              />
              {EDGE_STYLES[kind]?.label ?? words(kind)}
            </label>
          ))}
        </fieldset>
      )}
      <div className="relative min-h-0 flex-1">
        {error && (
          <div className="p-4">
            <ErrorBox error={error} retry={() => void mutate()} />
          </div>
        )}
        {!data && !error && (
          <div className="px-4">
            <Loading />
          </div>
        )}
        {data && data.memories.length === 0 && (
          <div className="p-4 md:p-6">
            <Empty>
              {entity || status ? "Nothing matches." : "Nothing is known yet. Teach it in the chat."}
            </Empty>
          </div>
        )}
        {flow && data && data.memories.length > 0 && !error && (
          <ReactFlow
            // Another graph is fitted into view again.
            key={`${entity} ${status}`}
            nodes={nodes}
            edges={flow.edges}
            nodeTypes={NODE_TYPES}
            // Not the fitView property: it runs before the sizes are known.
            onInit={(flow) => {
              setTimeout(() => void flow.fitView(FIT), 100);
            }}
            minZoom={0.1}
            nodesDraggable={false}
            nodesConnectable={false}
            edgesFocusable={false}
            onNodesChange={(changes) => {
              // Enter on a focused node arrives here, a click below.
              for (const change of changes) {
                if (change.type !== "select" || !change.selected) continue;
                const isEntity = data.entities.some((e) => e.id === change.id);
                setPicked({ kind: isEntity ? "entity" : "memory", id: change.id });
              }
            }}
            onPaneClick={() => setPicked(null)}
          >
            <Background gap={24} />
            <Controls showInteractive={false} fitViewOptions={FIT} position="bottom-right" />
          </ReactFlow>
        )}
        {data?.truncated && (
          <p className="absolute top-3 left-3 rounded-lg border bg-card px-3 py-2 text-xs">
            Only the newest 200 facts are shown. Choose one thing under Around.
          </p>
        )}
        {picked && (
          <aside
            aria-label="Details"
            className="absolute inset-y-0 right-0 w-full max-w-sm overflow-y-auto border-l bg-card p-5"
          >
            <div className="mb-3 flex justify-end">
              <Button
                variant="ghost"
                size="icon"
                aria-label="Close details"
                onClick={() => setPicked(null)}
              >
                <X aria-hidden />
              </Button>
            </div>
            {picked.kind === "memory" && <MemoryInfo id={picked.id} />}
            {pickedEntity && (
              <div className="flex flex-col items-start gap-3">
                <h2 className="text-lg font-semibold">{pickedEntity.name}</h2>
                <p className="text-sm text-muted-foreground">
                  {pickedEntity.type}
                  {pickedEntity.retired && ", retired. Its facts are no longer true."}
                  {pickedEntity.affected &&
                    ", may be affected, because something that it depends on was retired."}
                </p>
                <div className="flex gap-2">
                  <Link
                    href={`/timeline?entity=${pickedEntity.id}`}
                    className={buttonVariants({ variant: "outline" })}
                  >
                    Timeline
                  </Link>
                  <Button
                    variant="outline"
                    onClick={() => {
                      setEntity(pickedEntity.id);
                      setPicked(null);
                    }}
                  >
                    Show only this
                  </Button>
                </div>
              </div>
            )}
          </aside>
        )}
      </div>
      {data && data.memories.length > 0 && (
        <div aria-label="Colours" className="flex gap-1.5 overflow-x-auto border-t px-4 py-2 md:px-6">
          {STATES.map((state) => (
            <StateBadge key={state} state={state} />
          ))}
        </div>
      )}
    </div>
  );
}
