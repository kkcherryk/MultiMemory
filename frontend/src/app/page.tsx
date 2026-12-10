import type { Metadata } from "next";

import { Landing } from "@/components/landing";

export const metadata: Metadata = {
  title: { absolute: "MultiMemory: memory for AI agents that knows what changed" },
  description:
    "A conflict-aware, time-aware memory API for AI agents and chatbots. It decides whether new " +
    "information replaces, updates, coexists with or contradicts what is already known.",
  openGraph: {
    title: "MultiMemory",
    description: "Many sources, one current truth. Memory for AI agents that knows what changed.",
    images: ["/screens/graph.jpg"],
  },
};

export default function Home() {
  return <Landing />;
}
