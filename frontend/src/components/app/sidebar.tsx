"use client";

import {
  Activity,
  HeartPulse,
  CreditCard,
  GitFork,
  Inbox,
  LogOut,
  MessageSquare,
  Network,
  ScrollText,
  Settings,
  ShieldCheck,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { currentWorkspace } from "@/components/app/settings";
import { chooseWorkspace, session, useApi } from "@/lib/api";
import type { Conflict, Me, Page } from "@/lib/types";
import { cn } from "@/lib/utils";

const LINKS = [
  { href: "/chat", name: "Chat", icon: MessageSquare },
  { href: "/graph", name: "Memory graph", icon: Network },
  { href: "/timeline", name: "Timeline", icon: Activity },
  { href: "/decisions", name: "Decisions", icon: ScrollText },
  { href: "/conflicts", name: "Conflicts", icon: Inbox },
  { href: "/sources", name: "Sources", icon: ShieldCheck },
  { href: "/settings", name: "Settings", icon: Settings },
  { href: "/billing", name: "Billing", icon: CreditCard },
  { href: "/status", name: "Status", icon: HeartPulse },
];

// Pages that work without a login.
const OPEN = new Set(["/", "/login"]);

export function Sidebar() {
  const path = usePathname();
  const open = OPEN.has(path);
  const { data } = useApi<Page<Conflict>>(open ? null : "/conflicts?limit=1");
  const { data: me } = useApi<Me>(open ? null : "/auth/me");
  const waiting = data?.total ?? 0;
  if (path === "/login" || path === "/") return null; // they have their own header
  return (
    <aside className="sticky top-0 z-20 flex shrink-0 items-center gap-4 border-b bg-sidebar px-3 md:h-dvh md:w-56 md:flex-col md:items-stretch md:gap-0 md:border-r md:border-b-0 md:p-4">
      <Link href="/chat" className="flex shrink-0 items-center gap-2 py-3 font-semibold md:mb-4">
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
      {me && <Account me={me} />}
    </aside>
  );
}

function Account({ me }: { me: Me }) {
  const here = currentWorkspace(me);
  return (
    <div className="ml-auto flex shrink-0 items-center gap-2 md:mt-auto md:ml-0 md:flex-col md:items-stretch md:border-t md:pt-4">
      {me.workspaces.length > 1 ? (
        <select
          aria-label="Workspace"
          value={here?.id}
          onChange={(e) => {
            chooseWorkspace(e.target.value);
            window.location.reload(); // every page shows the other workspace from the start
          }}
          className="h-9 max-w-40 min-w-0 rounded-lg border border-input bg-background px-2 text-sm md:max-w-none"
        >
          {me.workspaces.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name}
            </option>
          ))}
        </select>
      ) : (
        <p className="truncate px-1 text-sm max-md:sr-only">{here?.name}</p>
      )}
      <p className="truncate px-1 text-xs text-muted-foreground max-md:sr-only">{me.user.email}</p>
      <button
        type="button"
        onClick={() =>
          void session("logout").finally(() => {
            chooseWorkspace(null);
            // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- a full load on purpose: it forgets the old login's data
            window.location.href = "/login"; // a full load forgets everything of the login
          })
        }
        className="flex h-10 shrink-0 items-center gap-2.5 rounded-lg px-3 text-sm text-muted-foreground outline-none hover:bg-sidebar-accent/50 hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        <LogOut aria-hidden className="size-4" />
        <span className="max-sm:sr-only">Log out</span>
      </button>
    </div>
  );
}
