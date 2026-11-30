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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, init);
  } catch {
    throw new ApiError("The dashboard server cannot be reached.", "offline", []);
  }
  return read<T>(response);
}

/** Pass null to wait, for example until an entity is chosen. */
export function useApi<T>(path: string | null) {
  return useSWR<T, ApiError>(path, (key: string) => request<T>(key), {
    shouldRetryOnError: false,
    keepPreviousData: true,
  });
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
