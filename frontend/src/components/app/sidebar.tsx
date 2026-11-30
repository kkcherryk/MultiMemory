"use client";

import { Activity, GitFork, Inbox, MessageSquare, Network, ScrollText, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { useApi } from "@/lib/api";
import type { Conflict, Page } from "@/lib/types";
import { cn } from "@/lib/utils";

const LINKS = [
  { href: "/chat", name: "Chat", icon: MessageSquare },
  { href: "/graph", name: "Memory graph", icon: Network },
  { href: "/timeline", name: "Timeline", icon: Activity },
  { href: "/decisions", name: "Decisions", icon: ScrollText },
  { href: "/conflicts", name: "Conflicts", icon: Inbox },
  { href: "/sources", name: "Sources", icon: ShieldCheck },
];

export function Sidebar() {
  const path = usePathname();
  const { data } = useApi<Page<Conflict>>("/conflicts?limit=1");
  const waiting = data?.total ?? 0;
  return (
    <aside className="sticky top-0 z-20 flex shrink-0 items-center gap-4 border-b bg-sidebar px-3 md:h-dvh md:w-56 md:flex-col md:items-stretch md:gap-0 md:border-r md:border-b-0 md:p-4">
      <Link href="/" className="flex shrink-0 items-center gap-2 py-3 font-semibold md:mb-4">
        <GitFork aria-hidden className="size-5 text-current-state" />
        <span className="max-md:sr-only">MultiMemory</span>
      </Link>
      <nav aria-label="Pages" className="flex min-w-0 gap-1 overflow-x-auto [scrollbar-width:none] md:flex-col">
        {LINKS.map(({ href, name, icon: Icon }) => {
          const here = path === href;
          return (
            <Link
              key={href}
              href={href}
              aria-current={here ? "page" : undefined}
              className={cn(
                "relative flex h-10 shrink-0 items-center gap-2.5 rounded-lg px-3 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                here
                  ? "bg-sidebar-accent font-medium"
                  : "text-muted-foreground hover:bg-sidebar-accent/50 hover:text-foreground",
              )}
            >
              <Icon aria-hidden className="size-4" />
              <span className={cn(!here && "max-sm:sr-only")}>{name}</span>
              {href === "/conflicts" && waiting > 0 && (
                <span className="ml-auto rounded-full bg-disputed-state px-1.5 text-xs font-medium text-black tabular-nums">
                  {waiting}
                  <span className="sr-only"> waiting</span>
                </span>
              )}
            </Link>
          );
        })}
      </nav>
    </aside>
  );
}
