// The browser only talks to Next.js. These rules decide what Next.js passes on to the API.
// No imports, so `node --test` can run them directly.

export const MAX_BODY = 1_000_000;
// The dashboard's own host names. In production add yours, comma separated:
// ALLOWED_HOSTS=multimemory.vercel.app,app.example.com
const HOSTS = new Set([
  "localhost",
  "127.0.0.1",
  ...(process.env.ALLOWED_HOSTS ?? "")
    .split(",")
    .map((host) => host.trim().toLowerCase())
    .filter(Boolean),
]);
const METHODS: Record<string, Set<string>> = {
  GET: new Set([
    "memories",
    "entities",
    "predicates",
    "decisions",
    "impacts",
    "graph",
    "conflicts",
    "sources",
    "health",
    "auth",
    "members",
    "api-keys",
    "billing",
  ]),
  POST: new Set([
    "ingest",
    "query",
    "conflicts",
    "memories",
    "workspaces",
    "members",
    "api-keys",
    "billing",
  ]),
  PATCH: new Set(["sources", "members"]),
  DELETE: new Set(["members", "api-keys"]),
};

export type Problem = { status: number; code: string; message: string };

export function hostOf(address: string): string | null {
  try {
    return new URL(address).hostname;
  } catch {
    return null;
  }
}

/** No other website may use the dashboard's login: the cookies would go along. */
export function findProblem(method: string, path: string[], headers: Headers): Problem | null {
  if (!HOSTS.has(hostOf(`http://${headers.get("host") ?? ""}`) ?? "")) {
    return { status: 400, code: "unknown_host", message: "This host name is not allowed." };
  }
  const origin = headers.get("origin");
  if (origin !== null && !HOSTS.has(hostOf(origin) ?? "")) {
    return {
      status: 403,
      code: "foreign_origin",
      message: "Requests from other websites are not allowed.",
    };
  }
  const blocked =
    !METHODS[method]?.has(path[0] ?? "") ||
    path.some((part) => part === "." || part === "..") ||
    (path[0] === "billing" && path[1] === "razorpay"); // Razorpay calls the API itself
  if (blocked) {
    return { status: 404, code: "not_found", message: "Not Found" };
  }
  const kind = (headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase();
  if ((method === "POST" || method === "PATCH") && kind !== "application/json" && kind !== "text/csv") {
    return {
      status: 415,
      code: "unsupported_media_type",
      message: "Send application/json or text/csv.",
    };
  }
  return null;
}

export function targetUrl(api: string, path: string[], search: string): string {
  // Encoded again, so a part can never become a path of its own.
  return `${api}/${path.map(encodeURIComponent).join("/")}${search}`;
}

export function problemResponse({ status, code, message }: Problem): Response {
  return Response.json({ error: { code, message, details: [], request_id: "" } }, { status });
}
