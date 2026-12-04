"use client";

import { Dialog } from "@base-ui/react/dialog";
import { Flag, X } from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { mutate as refresh } from "swr";

import {
  ErrorBox,
  FactLine,
  Field,
  Input,
  Loading,
  Provenance,
  StateBadge,
} from "@/components/app/bits";
import { Button } from "@/components/ui/button";
import { send, useApi } from "@/lib/api";
import { dayAndTime } from "@/lib/format";
import type { MemoryDetail } from "@/lib/types";

export function MemoryLink({ id, children }: { id: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger className="rounded underline underline-offset-4 outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50">
        {children}
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-black/60" />
        <Dialog.Popup className="fixed inset-x-4 top-1/2 z-50 mx-auto max-h-[85dvh] max-w-lg -translate-y-1/2 overflow-y-auto rounded-xl border bg-card p-5 outline-none">
          <div className="mb-4 flex items-start justify-between gap-4">
            <Dialog.Title className="font-semibold">Fact and provenance</Dialog.Title>
            <Dialog.Close render={<Button variant="ghost" size="icon" aria-label="Close" />}>
              <X aria-hidden />
            </Dialog.Close>
          </div>
          {open && <MemoryInfo id={id} />}
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function MemoryInfo({ id }: { id: string }) {
  const { data, error, mutate } = useApi<MemoryDetail>(`/memories/${id}`);
  if (error) return <ErrorBox error={error} retry={() => void mutate()} />;
  if (!data || data.memory.id !== id) return <Loading />;
  const { memory, decisions } = data;
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col items-start gap-2">
        <p className="text-base break-words">
          <FactLine memory={memory} />
        </p>
        <StateBadge state={memory.state} />
      </div>
      <div>
        <Provenance memory={memory} />
      </div>
      <section>
        <h3 className="mb-2 text-sm font-medium">Why it is as it is</h3>
        <ol className="flex flex-col gap-3 text-sm">
          {decisions.map((decision) => (
            <li key={decision.id}>
              <p className="break-words">{decision.explanation}</p>
              <p className="text-xs text-muted-foreground">
                {dayAndTime(decision.created_at)}, decided by {decision.method}
              </p>
            </li>
          ))}
        </ol>
      </section>
      <Link
        href={`/timeline?entity=${memory.entity_id}`}
        className="self-start text-sm underline underline-offset-4"
      >
        Timeline of {memory.entity}
      </Link>
      {(memory.status === "active" || memory.status === "historical") && (
        <FlagForm id={memory.id} />
      )}
    </div>
  );
}

/** "This is wrong": sends the fact to the conflicts inbox. Nothing is deleted. */
function FlagForm({ id }: { id: string }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  if (!open) {
    return (
      <Button variant="outline" className="self-start" onClick={() => setOpen(true)}>
        <Flag aria-hidden /> This is wrong
      </Button>
    );
  }
  async function submit() {
    setBusy(true);
    setError(undefined);
    try {
      await send("POST", `/memories/${id}/flag`, { reason: reason.trim() });
      await refresh(() => true);
    } catch (problem) {
      setError(problem);
    }
    setBusy(false);
  }
  return (
    <form
      className="flex flex-col gap-2 border-t pt-4"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <Field label="Why is it wrong? It goes to Conflicts, where you can reject or restore it.">
        <Input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <div className="flex gap-2">
        <Button type="submit" disabled={busy || !reason.trim()}>
          {busy ? "Sending..." : "Send to Conflicts"}
        </Button>
        <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
      {error !== undefined && <ErrorBox error={error} />}
    </form>
  );
}
