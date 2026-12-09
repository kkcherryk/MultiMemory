import { cookies } from "next/headers";

import {
  ACCESS_COOKIE,
  clearedCookies,
  isTokens,
  REFRESH_COOKIE,
  tokenCookies,
  type Tokens,
} from "@/lib/session";

export const API_URL = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

/** Secure cookies only travel over https. Behind a proxy, it says what the browser used. */
export function isSecure(request: Request): boolean {
  const forwarded = request.headers.get("x-forwarded-proto");
  return (forwarded ?? new URL(request.url).protocol.replace(":", "")) === "https";
}

export async function saveTokens(tokens: Tokens, secure: boolean): Promise<void> {
  const jar = await cookies();
  for (const { name, value, ...how } of tokenCookies(tokens, secure)) jar.set(name, value, how);
}

export async function forget(secure: boolean): Promise<void> {
  const jar = await cookies();
  for (const { name, value, ...how } of clearedCookies(secure)) jar.set(name, value, how);
}

export async function accessToken(): Promise<string | null> {
  return (await cookies()).get(ACCESS_COOKIE)?.value ?? null;
}

/** A new access token from the refresh token, or null when the login is over. */
export async function refreshLogin(secure: boolean): Promise<string | null> {
  const refresh = (await cookies()).get(REFRESH_COOKIE)?.value;
  if (!refresh) return null;
  try {
    const response = await fetch(`${API_URL}/auth/refresh`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ refresh_token: refresh }),
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    });
    const body: unknown = await response.json().catch(() => null);
    if (response.ok && isTokens(body)) {
      await saveTokens(body, secure);
      return body.access_token;
    }
    if (response.status === 401) await forget(secure);
  } catch {
    // The API is down: keep the cookies, so the login works again when it is back.
  }
  return null;
}
