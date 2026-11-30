import type { Metadata } from "next";

import { GraphView } from "@/components/app/graph";

export const metadata: Metadata = { title: "Memory graph" };

export default function Page() {
  return <GraphView />;
}
