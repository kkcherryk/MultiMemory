import { findProblem, MAX_BODY, problemResponse, targetUrl } from "@/lib/proxy";

const API_URL = process.env.API_INTERNAL_URL ?? "http://localhost:8000";
const TIMEOUT_MS = 180_000; // a batch asks the LLM many times

async function forward(request: Request, context: RouteContext<"/api/[...path]">) {
  const { path } = await context.params;
  const problem = findProblem(request.method, path, request.headers);
  if (problem) return problemResponse(problem);

  let body: ArrayBuffer | undefined;
  if (request.method !== "GET") {
    body = await request.arrayBuffer();
    if (body.byteLength > MAX_BODY) {
      return problemResponse({ status: 413, code: "too_large", message: "The text is too long." });
    }
  }
  try {
    const type = request.headers.get("content-type");
    const response = await fetch(targetUrl(API_URL, path, new URL(request.url).search), {
      method: request.method,
      headers: type && body ? { "content-type": type } : {},
      body,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    return new Response(await response.arrayBuffer(), {
      status: response.status,
      headers: {
        "content-type": response.headers.get("content-type") ?? "application/json",
        "cache-control": "no-store",
      },
    });
  } catch {
    return problemResponse({
      status: 502,
      code: "api_unreachable",
      message: "The MultiMemory API cannot be reached. Is the backend running?",
    });
  }
}

export { forward as GET, forward as PATCH, forward as POST };
