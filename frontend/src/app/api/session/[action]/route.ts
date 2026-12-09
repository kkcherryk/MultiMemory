// Log in, sign up and log out. The API's tokens go into httpOnly cookies, never to the browser.

import { cookies } from "next/headers";

import { findProblem, problemResponse } from "@/lib/proxy";
import { API_URL, forget, isSecure, saveTokens } from "@/lib/server-session";
import { ACTIONS, isTokens, REFRESH_COOKIE } from "@/lib/session";

const MAX_BODY = 10_000;

export async function POST(request: Request, context: RouteContext<"/api/session/[action]">) {
  const { action } = await context.params;
  // The same host, origin and JSON checks as every other API call.
  const problem = findProblem("POST", ["query"], request.headers);
  if (problem) return problemResponse(problem);
  if (!ACTIONS.has(action)) {
    return problemResponse({ status: 404, code: "not_found", message: "Not Found" });
  }
  const secure = isSecure(request);

  if (action === "logout") {
    const refresh = (await cookies()).get(REFRESH_COOKIE)?.value;
    if (refresh) {
      await fetch(`${API_URL}/auth/logout`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ refresh_token: refresh }),
        cache: "no-store",
        signal: AbortSignal.timeout(10_000),
      }).catch(() => null); // logged out here in any case
    }
    await forget(secure);
    return new Response(null, { status: 204 });
  }

  const body = await request.text();
  if (body.length > MAX_BODY) {
    return problemResponse({ status: 413, code: "too_large", message: "Too long." });
  }
  try {
    const response = await fetch(`${API_URL}/auth/${action}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(20_000),
    });
    const answer: unknown = await response.json().catch(() => null);
    if (response.ok && isTokens(answer)) {
      await saveTokens(answer, secure);
      return Response.json({ ok: true }, { headers: { "cache-control": "no-store" } });
    }
    return Response.json(answer ?? {}, { status: response.ok ? 502 : response.status });
  } catch {
    return problemResponse({
      status: 502,
      code: "api_unreachable",
      message: "The MultiMemory API cannot be reached. Is the backend running?",
    });
  }
}
