"use client";

import { SendHorizontal, SlidersHorizontal } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { mutate } from "swr";

import { ErrorBox, Field, Input, Loading, Select, Textarea } from "@/components/app/bits";
import { MemoryLink } from "@/components/app/memory-dialog";
import { Button } from "@/components/ui/button";
import { send } from "@/lib/api";
import { setting, span, splitMarks, toMoment, words } from "@/lib/format";
import type { Citation, Fact, QueryAnswer } from "@/lib/types";
import { cn } from "@/lib/utils";

type Mode = "ask" | "teach";
type Message = {
  id: number;
  mode: Mode;
  text: string;
  facts?: Fact[];
  answer?: QueryAnswer;
  error?: unknown;
};

const SOURCES = ["user_chat", "document", "system_log", "api", "web"];
const EXAMPLES: [Mode, string][] = [
  ["teach", "Server A uses Python 3.10"],
  ["teach", "Server A was migrated to Python 3.12"],
  ["ask", "Which Python does Server A use?"],
  ["ask", "Which Python did Server A use before the migration?"],
];

export function Chat() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [mode, setMode] = useState<Mode>("teach");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [options, setOptions] = useState(false);
  const [source, setSource] = useState({ type: "user_chat", name: "dashboard" });
  const [when, setWhen] = useState("");
  const [place, setPlace] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const next = useRef(1);

  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [messages, busy]);

  async function submit() {
    const sent = text.trim();
    if (!sent || busy) return;
    setBusy(true);
    setText("");
    const message: Message = { id: next.current++, mode, text: sent };
    setMessages((all) => [...all, message]);
    const moment = toMoment(when);
    const body = {
      text: sent,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      ...(moment && { timestamp: moment }),
      ...(place.trim() && { context: { setting: place.trim() } }),
    };
    let result: Partial<Message>;
    try {
      if (mode === "teach") {
        const name = source.name.trim() || "dashboard";
        const made = await send<{ facts: Fact[] }>("POST", "/ingest", {
          ...body,
          source: { type: source.type, name },
        });
        result = { facts: made.facts };
        void mutate(() => true); // every page may show something new
      } else {
        result = { answer: await send<QueryAnswer>("POST", "/query", body) };
      }
    } catch (error) {
      result = { error };
      setText((typed) => typed || sent); // nothing typed is lost
    }
    setMessages((all) => all.map((m) => (m.id === message.id ? { ...m, ...result } : m)));
    setBusy(false);
  }

  return (
    <div className="mx-auto flex h-[calc(100dvh-4rem)] max-w-3xl flex-col px-4 md:h-dvh md:px-8">
      <div className="flex-1 overflow-y-auto py-8" aria-live="polite">
        <h1 className={cn("text-2xl font-semibold tracking-tight", messages.length && "sr-only")}>
          Chat
        </h1>
        {messages.length === 0 && (
          <>
            <p className="mt-1 text-sm text-muted-foreground">
              Teach it facts, then ask about them. Try these in order:
            </p>
            <ul className="mt-4 flex flex-col items-start gap-2">
              {EXAMPLES.map(([kind, example]) => (
                <li key={example}>
                  <Button
                    variant="outline"
                    className="h-auto py-2 text-left whitespace-normal"
                    onClick={() => {
                      setMode(kind);
                      setText(example);
                    }}
                  >
                    <span className="text-muted-foreground">
                      {kind === "teach" ? "Teach" : "Ask"}
                    </span>
                    {example}
                  </Button>
                </li>
              ))}
            </ul>
          </>
        )}
        <ol className="flex flex-col gap-6">
          {messages.map((message) => (
            <li key={message.id} className="flex flex-col gap-3">
              <p className="max-w-[85%] self-end rounded-2xl rounded-br-sm bg-secondary px-4 py-2 break-words whitespace-pre-wrap">
                <span className="sr-only">{message.mode === "teach" ? "Taught" : "Asked"}: </span>
                {message.text}
              </p>
              {message.facts && <Facts facts={message.facts} />}
              {message.answer && <Answer answer={message.answer} />}
              {message.error !== undefined && <ErrorBox error={message.error} />}
            </li>
          ))}
        </ol>
        {busy && <Loading what={mode === "teach" ? "Reading and deciding" : "Looking it up"} />}
        <div ref={end} />
      </div>

      <form
        className="border-t py-4"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <div className="mb-2 flex items-center justify-between gap-2">
          <div role="radiogroup" aria-label="What to do" className="flex rounded-lg border p-0.5">
            {(["teach", "ask"] as const).map((kind) => (
              <label
                key={kind}
                className={cn(
                  "cursor-pointer rounded-md px-3 py-1.5 text-sm has-focus-visible:ring-3 has-focus-visible:ring-ring/50",
                  mode === kind ? "bg-secondary font-medium" : "text-muted-foreground",
                )}
              >
                <input
                  type="radio"
                  name="mode"
                  className="sr-only"
                  checked={mode === kind}
                  onChange={() => setMode(kind)}
                />
                {kind === "teach" ? "Teach" : "Ask"}
              </label>
            ))}
          </div>
          <Button
            type="button"
            variant="ghost"
            aria-expanded={options}
            onClick={() => setOptions(!options)}
          >
            <SlidersHorizontal aria-hidden /> Details
          </Button>
        </div>
        {options && (
          <div className="mb-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
            {mode === "teach" && (
              <>
                <Field label="Kind of source">
                  <Select
                    value={source.type}
                    onChange={(e) => setSource({ ...source, type: e.target.value })}
                  >
                    {SOURCES.map((type) => (
                      <option key={type} value={type}>
                        {words(type)}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Name of source">
                  <Input
                    value={source.name}
                    maxLength={100}
                    onChange={(e) => setSource({ ...source, name: e.target.value })}
                  />
                </Field>
              </>
            )}
            <Field label={mode === "teach" ? "Written at (empty: now)" : "Asked at (empty: now)"}>
              <Input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />
            </Field>
            <Field label="Only for a setting, such as work">
              <Input value={place} maxLength={100} onChange={(e) => setPlace(e.target.value)} />
            </Field>
          </div>
        )}
        <div className="flex items-end gap-2">
          <Textarea
            aria-label={mode === "teach" ? "A fact to remember" : "A question"}
            placeholder={mode === "teach" ? "Tell it something..." : "Ask something..."}
            className="max-h-40 min-h-11 flex-1 field-sizing-content"
            rows={1}
            maxLength={mode === "teach" ? 8000 : 1000}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void submit();
              }
            }}
          />
          <Button type="submit" aria-label="Send" className="size-11" disabled={busy || !text.trim()}>
            <SendHorizontal aria-hidden />
          </Button>
        </div>
      </form>
    </div>
  );
}

function Facts({ facts }: { facts: Fact[] }) {
  if (facts.length === 0) {
    return <p className="text-sm text-muted-foreground">I found no fact in this text.</p>;
  }
  return (
    <ul className="flex flex-col gap-3">
      {facts.map((fact, index) => (
        <li key={fact.memory_id ?? index} className="border-l-2 border-current-state pl-4">
          <p>
            {fact.subject_name} {fact.negated && <strong>not </strong>}
            {words(fact.predicate)} <span className="font-mono">{fact.object_value}</span>
          </p>
          <p className="mt-1 text-sm text-muted-foreground">{fact.explanation}</p>
          {fact.memory_id && <MemoryLink id={fact.memory_id}>Where it comes from</MemoryLink>}
        </li>
      ))}
    </ul>
  );
}

function Answer({ answer }: { answer: QueryAnswer }) {
  const parts = splitMarks(
    answer.text,
    answer.citations.map((c) => c.number),
  );
  return (
    <div className="flex flex-col gap-3">
      <p className="text-lg leading-relaxed">
        {parts.map((part, index) =>
          typeof part === "number" ? (
            <sup key={index} className="font-mono text-xs text-current-state">
              [{part}]
            </sup>
          ) : (
            <span key={index}>{part}</span>
          ),
        )}
      </p>
      {answer.notes.map((note) => (
        <p key={note} className="text-sm text-muted-foreground">
          {note}
        </p>
      ))}
      {answer.citations.length > 0 && (
        <ol className="flex flex-col gap-2 text-sm" aria-label="Evidence">
          {answer.citations.map((citation) => (
            <Evidence key={citation.number} citation={citation} />
          ))}
        </ol>
      )}
      {answer.method === "template" && (
        <p className="text-xs text-muted-foreground">
          Worded by code, because the language model was unavailable or its wording did not pass the
          check.
        </p>
      )}
    </div>
  );
}

function Evidence({ citation }: { citation: Citation }) {
  const context = setting(citation.context);
  const facts = citation.path.length
    ? citation.path.join(" → ")
    : `${citation.negated ? "not " : ""}${words(citation.predicate)} ${citation.value}`;
  const id = citation.memory_ids[0];
  return (
    <li className="flex gap-3">
      <span className="font-mono text-current-state">[{citation.number}]</span>
      <div className="min-w-0">
        <p className={cn("break-words", !citation.present && "text-muted-foreground")}>
          {facts}
          {context && ` (${context})`}
          {citation.disputed && <span className="text-disputed-state"> disputed</span>}
        </p>
        <p className="text-muted-foreground">
          {!(citation.path.length && citation.predicate === "depends_on") && span(citation)}
          {citation.source && `, from ${citation.source}`}{" "}
          {id && <MemoryLink id={id}>Details</MemoryLink>}
        </p>
      </div>
    </li>
  );
}
