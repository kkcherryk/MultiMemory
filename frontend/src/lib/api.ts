"use client";

import useSWR from "swr";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly code: string,
    readonly details: string[],
  ) {
    super(message);
  }
}

async function read<T>(response: Response): Promise<T> {
  const body = await response.json().catch(() => null);
  if (response.ok && body !== null) return body as T;
  const error = body?.error;
  throw new ApiError(
    typeof error?.message === "string" ? error.message : "Something went wrong.",
    typeof error?.code === "string" ? error.code : "unknown",
    Array.isArray(error?.details) ? error.details : [],
  );
}

const WORKSPACE_KEY = "multimemory.workspace";

/** The workspace chosen in the sidebar. Not secret: the API checks that you are a member. */
export function chosenWorkspace(): string | null {
  return typeof window === "undefined" ? null : window.localStorage.getItem(WORKSPACE_KEY);
}

export function chooseWorkspace(id: string | null) {
  if (id) window.localStorage.setItem(WORKSPACE_KEY, id);
  else window.localStorage.removeItem(WORKSPACE_KEY);
}

function toLogin() {
  const here = window.location.pathname + window.location.search;
  if (!window.location.pathname.startsWith("/login")) {
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- a full load on purpose: it forgets the old login's data
    window.location.href = `/login?next=${encodeURIComponent(here)}`;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  const headers = new Headers(init?.headers);
  const workspace = chosenWorkspace();
  if (workspace) headers.set("x-workspace-id", workspace);
  try {
    response = await fetch(`/api${path}`, { ...init, headers });
  } catch {
    throw new ApiError("The dashboard server cannot be reached.", "offline", []);
  }
  if (response.status === 401) toLogin();
  if (response.status === 403 && workspace) {
    // Removed from the chosen workspace: fall back to your own, once.
    chooseWorkspace(null);
  }
  if (response.status === 204) return undefined as T;
  return read<T>(response);
}

/** Pass null to wait, for example until an entity is chosen. */
export function useApi<T>(path: string | null) {
  return useSWR<T, ApiError>(path, (key: string) => request<T>(key), {
    shouldRetryOnError: false,
    keepPreviousData: true,
  });
}

export function remove<T>(path: string): Promise<T> {
  return request<T>(path, { method: "DELETE" });
}

/** Log in, sign up or log out. The tokens stay on the dashboard server, in httpOnly cookies. */
export async function session(action: "login" | "signup" | "logout", body: unknown = {}) {
  let response: Response;
  try {
    response = await fetch(`/api/session/${action}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new ApiError("The dashboard server cannot be reached.", "offline", []);
  }
  if (response.status === 204) return;
  await read<unknown>(response);
}

export function send<T>(method: "POST" | "PATCH", path: string, body: unknown): Promise<T> {
  return request<T>(path, {
    method,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function query(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}
