// How the dashboard keeps a login. No imports, so `node --test` can run it directly.
//
// The tokens never reach the browser's JavaScript. The Next.js server keeps them in httpOnly
// cookies, which scripts cannot read, so even an injected script could not steal a login. The
// server adds the access token to every request that it passes on to the API.

export const ACCESS_COOKIE = "mm_access";
export const REFRESH_COOKIE = "mm_refresh";
export const ACTIONS = new Set(["login", "signup", "logout"]);

export type Tokens = { access_token: string; refresh_token: string; expires_in: number };

export type CookieOptions = {
  httpOnly: true;
  sameSite: "strict";
  secure: boolean;
  path: string;
  maxAge: number;
};

/** Strict: the browser never sends them along with a request that another website starts. */
function options(path: string, maxAge: number, secure: boolean): CookieOptions {
  return { httpOnly: true, sameSite: "strict", secure, path, maxAge };
}

export function tokenCookies(tokens: Tokens, secure: boolean, refreshDays = 30) {
  return [
    // Gone a little before the token runs out, so the server refreshes in time.
    {
      name: ACCESS_COOKIE,
      value: tokens.access_token,
      ...options("/", Math.max(tokens.expires_in - 30, 1), secure),
    },
    // Only sent to /api, where it is needed.
    {
      name: REFRESH_COOKIE,
      value: tokens.refresh_token,
      ...options("/api", refreshDays * 24 * 3600, secure),
    },
  ];
}

export function clearedCookies(secure: boolean) {
  return [
    { name: ACCESS_COOKIE, value: "", ...options("/", 0, secure) },
    { name: REFRESH_COOKIE, value: "", ...options("/api", 0, secure) },
  ];
}

export function isTokens(body: unknown): body is Tokens {
  return (
    typeof body === "object" &&
    body !== null &&
    typeof (body as Tokens).access_token === "string" &&
    typeof (body as Tokens).refresh_token === "string" &&
    typeof (body as Tokens).expires_in === "number"
  );
}

/** Where to go after logging in: only a page of this site, never another website. */
export function safeNext(next: string | null): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) {
    return "/chat";
  }
  return next;
}
