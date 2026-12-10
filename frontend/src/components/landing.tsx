import {
  ArrowRight,
  BookOpen,
  Clock,
  GitMerge,
  Layers,
  Network,
  ScrollText,
  ShieldCheck,
  Webhook,
} from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import type { ReactNode } from "react";

import { buttonVariants } from "@/components/ui/button";
import plans from "@/lib/plans.json";
import type { Plan } from "@/lib/types";
import { cn } from "@/lib/utils";

const REPO = "https://github.com/kkcherryk/MultiMemory";
const DOCS = `${REPO}/blob/main/docs/API.md`;
const SIGN_UP = "/login?mode=signup";

const ACTIONS: [string, string][] = [
  ["Replace", "Server A moved to Python 3.12: 3.10 becomes history, with the day it ended."],
  ["Update", "Adds detail to a fact without throwing the fact away."],
  ["Keep both", "Likes tea and coffee. Python at college, JavaScript at work."],
  ["Merge", "The same fact said in other words is stored once, and counted as confirmed."],
  ["Reject", "A weak source cannot overrule a strong, confident one. Kept for the record."],
  ["Ask you", "When it is truly unclear, it goes to your inbox instead of guessing."],
];

const FEATURES: [typeof Clock, string, string][] = [
  [Clock, "Time-aware", "What is true now, and what was true on any day. Facts that arrive late fall into place."],
  [ShieldCheck, "Knows its sources", "Every fact keeps where it came from and how much that source is trusted."],
  [ScrollText, "Explains itself", "Each decision is written down in plain words, with the signals behind it."],
  [Network, "A memory graph", "See which facts replaced, confirmed or contradict each other."],
  [Layers, "Context", "Facts that are only true somewhere stay apart instead of fighting."],
  [Webhook, "Built for agents", "A REST API, a Python SDK, API keys and signed webhooks."],
];

const SCREENS = [
  ["/screens/graph.jpg", "The memory graph: current facts bright, past facts grey, conflicts red."],
  ["/screens/timeline.jpg", "A timeline: every value a fact had, and when."],
  ["/screens/decisions.jpg", "The decision log: what was decided, and why."],
];

const CODE = `from multimemory import Client

memory = Client()  # reads MULTIMEMORY_API_KEY
memory.add("Server A uses Python 3.10", source_type="document")
memory.add("Server A was migrated to Python 3.12", source_type="system_log")

memory.query("Which Python does Server A use?")["text"]
# for example: "3.12 (since 14 Nov, from system logs). Previously 3.10."`;

function amount(value: number | null): string {
  return value === null ? "No limit" : value.toLocaleString("en-IN");
}

function Section({ id, title, lead, children }: {
  id?: string;
  title: string;
  lead?: string;
  children: ReactNode;
}) {
  return (
    <section id={id} className="mx-auto w-full max-w-5xl px-5 py-16 md:py-20">
      <h2 className="text-2xl font-semibold tracking-tight md:text-3xl">{title}</h2>
      {lead && <p className="mt-3 max-w-2xl text-muted-foreground">{lead}</p>}
      <div className="mt-8">{children}</div>
    </section>
  );
}

function Fact({ value, note, state }: { value: string; note: string; state: "now" | "past" | "wrong" }) {
  return (
    <li
      className={cn(
        "flex items-baseline justify-between gap-3 rounded-lg border px-3 py-2 font-mono text-sm",
        state === "now" && "border-current-state/60 text-foreground",
        state === "past" && "border-dashed text-muted-foreground",
        state === "wrong" && "border-disputed-state/60 text-foreground",
      )}
    >
      <span>{value}</span>
      <span className="font-sans text-xs text-muted-foreground">{note}</span>
    </li>
  );
}

function Problem() {
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <div className="rounded-xl border p-5">
        <p className="text-sm font-medium text-muted-foreground">A plain AI memory</p>
        <ul className="mt-4 space-y-2">
          <Fact value="Server A: Python 3.10" note="stored" state="wrong" />
          <Fact value="Server A: Python 3.12" note="stored" state="wrong" />
        </ul>
        <p className="mt-4 text-sm text-muted-foreground">
          Two answers, no way to tell which one is true. The agent picks one, sometimes the old
          one.
        </p>
      </div>
      <div className="rounded-xl border border-current-state/40 p-5">
        <p className="text-sm font-medium text-current-state">MultiMemory</p>
        <ul className="mt-4 space-y-2">
          <Fact value="Server A: Python 3.12" note="true since 14 Nov" state="now" />
          <Fact value="Server A: Python 3.10" note="true until 14 Nov" state="past" />
        </ul>
        <p className="mt-4 text-sm text-muted-foreground">
          One current fact, one historical fact, and a note: &ldquo;Replaced: newer, and from
          system logs.&rdquo;
        </p>
      </div>
    </div>
  );
}

function Pricing() {
  return (
    <ul className="grid gap-4 md:grid-cols-3">
      {(plans as Plan[]).map((plan) => (
        <li
          key={plan.name}
          className={cn("flex flex-col rounded-xl border p-5", plan.name === "pro" && "border-primary")}
        >
          <h3 className="font-medium">{plan.title}</h3>
          <p className="mt-2 text-3xl font-semibold">
            {plan.price_inr === 0 ? "₹0" : `₹${amount(plan.price_inr)}`}
            <span className="text-sm font-normal text-muted-foreground"> / month</span>
          </p>
          <ul className="mt-4 flex-1 space-y-1.5 text-sm text-muted-foreground">
            <li>{amount(plan.ingests)} texts taught a month</li>
            <li>{amount(plan.queries)} questions a month</li>
            <li>{amount(plan.memories)} stored facts</li>
            <li>{amount(plan.members)} members</li>
          </ul>
          <Link
            href={SIGN_UP}
            className={cn(
              buttonVariants({ size: "lg", variant: plan.name === "pro" ? "default" : "outline" }),
              "mt-6",
            )}
          >
            {plan.price_inr === 0 ? "Start free" : `Start free, upgrade to ${plan.title}`}
          </Link>
        </li>
      ))}
    </ul>
  );
}

export function Landing() {
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="sticky top-0 z-20 border-b bg-background/80 backdrop-blur">
        <nav aria-label="Site" className="mx-auto flex h-14 max-w-5xl items-center gap-5 px-5 text-sm">
          <Link href="/" className="mr-auto flex items-center gap-2 font-semibold">
            <GitMerge aria-hidden className="size-5 text-current-state" />
            MultiMemory
          </Link>
          <a href="#how" className="text-muted-foreground hover:text-foreground max-sm:hidden">
            How it works
          </a>
          <a href="#pricing" className="text-muted-foreground hover:text-foreground max-sm:hidden">
            Pricing
          </a>
          <a href={DOCS} className="text-muted-foreground hover:text-foreground">
            Docs
          </a>
          <Link href="/login" className={buttonVariants({ variant: "outline" })}>
            Log in
          </Link>
        </nav>
      </header>

      <main className="flex-1">
        <section className="mx-auto w-full max-w-5xl px-5 pt-16 pb-10 md:pt-28">
          <p className="text-sm font-medium text-current-state">Memory for AI agents and chatbots</p>
          <h1 className="mt-3 max-w-3xl text-4xl font-semibold tracking-tight md:text-6xl">
            Many sources, one current truth.
          </h1>
          <p className="mt-5 max-w-2xl text-lg text-muted-foreground">
            Information goes out of date, repeats itself and contradicts itself. MultiMemory decides
            what each new fact does to what is already known, and remembers what is true, what was
            true, and how it knows.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Link href={SIGN_UP} className={buttonVariants({ size: "lg" })}>
              Start free <ArrowRight aria-hidden />
            </Link>
            <a href={DOCS} className={buttonVariants({ size: "lg", variant: "outline" })}>
              <BookOpen aria-hidden /> Read the docs
            </a>
          </div>
        </section>

        <Section
          title="The problem with remembering everything"
          lead="Most AI memory stores every fact and retrieves the closest ones. When facts change, it keeps both, and the agent has to guess."
        >
          <Problem />
        </Section>

        <Section
          id="how"
          title="Six decisions, every one explained"
          lead="For each new fact, MultiMemory finds the facts it touches and chooses what to do. Clear cases follow rules; only unclear ones ask a language model, and truly unclear ones ask you."
        >
          <ol className="grid gap-x-8 gap-y-6 sm:grid-cols-2 lg:grid-cols-3">
            {ACTIONS.map(([name, text], index) => (
              <li key={name} className="border-t pt-4">
                <p className="text-xs text-muted-foreground">{String(index + 1).padStart(2, "0")}</p>
                <h3 className="mt-1 font-medium">{name}</h3>
                <p className="mt-1 text-sm text-muted-foreground">{text}</p>
              </li>
            ))}
          </ol>
        </Section>

        <Section title="What you get">
          <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map(([Icon, title, text]) => (
              <li key={title} className="rounded-xl border p-5">
                <Icon aria-hidden className="size-5 text-current-state" />
                <h3 className="mt-3 font-medium">{title}</h3>
                <p className="mt-1 text-sm text-muted-foreground">{text}</p>
              </li>
            ))}
          </ul>
        </Section>

        <Section
          title="Six lines to a memory that keeps up"
          lead="Send what your agent hears; ask when it needs to know. The answer cites its facts and mentions what changed."
        >
          <pre className="overflow-x-auto rounded-xl border bg-muted/40 p-5 text-sm leading-relaxed">
            <code>{CODE}</code>
          </pre>
        </Section>

        <Section title="See it">
          <ul className="grid gap-6 md:grid-cols-3">
            {SCREENS.map(([src, caption]) => (
              <li key={src}>
                <figure>
                  <a href={src} aria-label={`${caption} (full size)`}>
                    <Image
                      src={src}
                      alt={caption}
                      width={800}
                      height={480}
                      className="rounded-lg border transition-colors hover:border-current-state/60"
                      sizes="(min-width: 768px) 33vw, 100vw"
                    />
                  </a>
                  <figcaption className="mt-2 text-sm text-muted-foreground">{caption}</figcaption>
                </figure>
              </li>
            ))}
          </ul>
        </Section>

        <Section
          id="pricing"
          title="Pricing"
          lead="Start free. Pay in rupees, through Razorpay, when you need more. Cancel any time; the plan stays until the paid month ends."
        >
          <Pricing />
        </Section>

        <section className="mx-auto w-full max-w-5xl px-5 py-16 text-center md:py-24">
          <h2 className="text-2xl font-semibold tracking-tight md:text-3xl">
            Give your agent a memory it can trust.
          </h2>
          <Link href={SIGN_UP} className={cn(buttonVariants({ size: "lg" }), "mt-6")}>
            Start free <ArrowRight aria-hidden />
          </Link>
        </section>
      </main>

      <footer className="border-t">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-6 gap-y-2 px-5 py-6 text-sm text-muted-foreground">
          <span className="mr-auto">MultiMemory</span>
          <a href={DOCS} className="hover:text-foreground">
            API guide
          </a>
          <a href={REPO} className="hover:text-foreground">
            GitHub
          </a>
          <Link href="/login" className="hover:text-foreground">
            Log in
          </Link>
        </div>
      </footer>
    </div>
  );
}
