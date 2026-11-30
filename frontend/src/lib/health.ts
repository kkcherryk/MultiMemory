export type Health = {
  status: "ok" | "degraded";
  app: string;
  database: "up" | "down";
  pgvector: "installed" | "missing" | "unknown";
};

// Runs on the Next.js server, so the browser never needs the backend's address.
const API_URL = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

function isHealth(body: unknown): body is Health {
  return (
    typeof body === "object" &&
    body !== null &&
    "status" in body &&
    "database" in body &&
    "pgvector" in body
  );
}

/** Returns null when the backend cannot be reached, or something else answers on its port. */
export async function fetchHealth(): Promise<Health | null> {
  try {
    const response = await fetch(`${API_URL}/health`, {
      cache: "no-store",
      signal: AbortSignal.timeout(8000),
    });
    // A 503 still carries a useful body that says which part is broken.
    if (!response.ok && response.status !== 503) return null;
    const body: unknown = await response.json();
    return isHealth(body) ? body : null;
  } catch {
    return null;
  }
}
