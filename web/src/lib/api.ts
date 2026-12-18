// Every call goes to /api on this origin (the app proxies it to the Python API on this machine), with the session
// cookie the API set. A change also carries the CSRF token the API gave at sign-in; it is kept in memory only.

export class ApiError extends Error {
  status: number;
  kind: string;

  constructor(status: number, kind: string, message: string) {
    super(message);
    this.status = status;
    this.kind = kind;
  }
}

let csrfToken: string | null = null;

export function setCsrf(token: string | null) {
  csrfToken = token;
}

async function parse(response: Response): Promise<unknown> {
  const type = response.headers.get("content-type") ?? "";
  if (type.includes("application/json")) return response.json();
  return response.text();
}

export async function api<T>(path: string, init: { method?: string; body?: unknown; signal?: AbortSignal } = {}) {
  const method = init.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      credentials: "same-origin",
      cache: "no-store",
      signal: init.signal,
    });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiError(0, "offline", "The engine on this machine is not answering. Is `ipo-note serve` running?");
  }
  const payload = await parse(response);
  if (!response.ok) {
    const body = (payload ?? {}) as { error?: string; message?: string };
    const proxyDown = response.status >= 500 && typeof payload === "string";
    throw new ApiError(
      response.status,
      proxyDown ? "offline" : (body.error ?? "error"),
      proxyDown
        ? "The engine on this machine is not answering. Is `ipo-note serve` running?"
        : (body.message ?? `The request failed (${response.status}).`),
    );
  }
  return payload as T;
}

export const get = <T,>(path: string, signal?: AbortSignal) => api<T>(path, { signal });
export const post = <T,>(path: string, body: unknown) => api<T>(path, { method: "POST", body });

export function pageImageUrl(runId: string, docId: string, page: number) {
  return `/api/runs/${encodeURIComponent(runId)}/documents/${encodeURIComponent(docId)}/pages/${page}`;
}

export function fileUrl(runId: string, version: number, name: string) {
  return `/api/runs/${encodeURIComponent(runId)}/files/${version}/${encodeURIComponent(name)}`;
}
