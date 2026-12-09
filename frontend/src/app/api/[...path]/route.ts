import { findProblem, MAX_BODY, problemResponse, targetUrl } from "@/lib/proxy";
import { accessToken, API_URL, isSecure, refreshLogin } from "@/lib/server-session";

const TIMEOUT_MS = 180_000; // a batch asks the LLM many times

async function forward(request: Request, context: RouteContext<"/api/[...path]">) {
  const { path } = await context.params;
  const problem = findProblem(request.method, path, request.headers);
  if (problem) return problemResponse(problem);

  let body: ArrayBuffer | undefined;
  if (request.method === "POST" || request.method === "PATCH") {
    body = await request.arrayBuffer();
    if (body.byteLength > MAX_BODY) {
      return problemResponse({ status: 413, code: "too_large", message: "The text is too long." });
    }
  }
  const secure = isSecure(request);
  const url = targetUrl(API_URL, path, new URL(request.url).search);

  async function send(token: string | null): Promise<Response> {
    const headers: Record<string, string> = {};
    const type = request.headers.get("content-type");
    if (type && body) headers["content-type"] = type;
    if (token) headers.authorization = `Bearer ${token}`;
    // Which workspace to use. The API refuses it unless this person is a member.
    const workspace = request.headers.get("x-workspace-id");
    if (workspace) headers["x-workspace-id"] = workspace;
    return fetch(url, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  }

  try {
    let token = (await accessToken()) ?? (await refreshLogin(secure));
    let response = await send(token);
    // The access token ran out between our check and the API's: refresh once and try again.
    if (response.status === 401 && token) {
      token = await refreshLogin(secure);
      if (token) response = await send(token);
    }
    return new Response(response.status === 204 ? null : await response.arrayBuffer(), {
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

export { forward as DELETE, forward as GET, forward as PATCH, forward as POST };
