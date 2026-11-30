import { connection } from "next/server";

import { Badge } from "@/components/ui/badge";
import { fetchHealth } from "@/lib/health";

export async function SystemStatus() {
  await connection(); // check on every visit, never at build time
  const health = await fetchHealth();

  const rows = [
    { name: "Backend API", value: health ? "reachable" : "unreachable", ok: health !== null },
    { name: "PostgreSQL", value: health?.database ?? "unknown", ok: health?.database === "up" },
    {
      name: "pgvector",
      value: health?.pgvector ?? "unknown",
      ok: health?.pgvector === "installed",
    },
  ];

  return (
    <ul className="divide-y">
      {rows.map((row) => (
        <li key={row.name} className="flex items-center justify-between py-3">
          <span>{row.name}</span>
          <Badge variant={row.ok ? "secondary" : "destructive"}>{row.value}</Badge>
        </li>
      ))}
    </ul>
  );
}
