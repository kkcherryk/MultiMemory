import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { PageBody } from "@/components/app/bits";
import { SystemStatus } from "@/components/system-status";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

const STEPS = [
  ["Tell it something", "One text can hold several facts. Each gets a source and a time."],
  ["It decides", "Replace, add, keep both, merge, reject, or ask you. Every choice is explained."],
  ["Ask about any time", "Now, last month, or before the migration. Answers cite their facts."],
];

export const metadata: Metadata = { title: "Status" };

export default function Status() {
  return (
    <PageBody className="flex flex-col gap-10">
      <header className="pt-4 md:pt-12">
        <h1 className="text-4xl font-semibold tracking-tight md:text-5xl">
          Many sources,
          <br />
          one current truth.
        </h1>
        <p className="mt-4 max-w-xl text-lg text-muted-foreground">
          MultiMemory remembers what is true, what was true, and how it knows.
        </p>
        <div className="mt-6 flex flex-wrap gap-3">
          <Link href="/chat" className={buttonVariants({ size: "lg" })}>
            Start in the chat
          </Link>
          <Link href="/graph" className={buttonVariants({ size: "lg", variant: "outline" })}>
            See the memory graph
          </Link>
        </div>
      </header>
      <ol className="grid gap-4 md:grid-cols-3">
        {STEPS.map(([title, text]) => (
          <li key={title} className="border-t pt-4">
            <h2 className="font-medium">{title}</h2>
            <p className="mt-1 text-sm text-muted-foreground">{text}</p>
          </li>
        ))}
      </ol>
      <Card className="max-w-lg">
        <CardHeader>
          <CardTitle>System status</CardTitle>
        </CardHeader>
        <CardContent>
          <Suspense fallback={<p className="text-muted-foreground">Checking services...</p>}>
            <SystemStatus />
          </Suspense>
        </CardContent>
      </Card>
    </PageBody>
  );
}
