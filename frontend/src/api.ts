import { getSession, setSession } from "./session";

const API_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export function apiUrl(path: string): string {
  return `${API_URL}${path}`;
}

export class ApiError extends Error {
  constructor(message: string, public status: number, public code?: string) {
    super(message);
  }
}

async function clearSessionAndRedirect(): Promise<void> {
  setSession(null);
  if (window.location.pathname !== "/login") {
    window.location.replace("/login");
  }
}

export async function apiFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getSession()?.access_token;

  if (!token) {
    await clearSessionAndRedirect();
    throw new ApiError("Your session has expired. Please sign in again.", 401);
  }

  const headers = new Headers(options.headers);
  headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const response = await fetch(`${API_URL}${path}`, { ...options, headers });
  if (!response.ok) {
    let message = "Request failed.";
    let code: string | undefined;
    try {
      const body = (await response.json()) as {
        detail?: string | { code?: string; message?: string };
      };
      if (typeof body.detail === "string") {
        message = body.detail;
      } else if (body.detail?.message) {
        message = body.detail.message;
        code = body.detail.code;
      }
    } catch {
      // FastAPI/proxy failures may return plain text. Keep a useful message in
      // the UI without exposing server internals.
      message = response.status >= 500
        ? "The analysis service could not complete this request. Please try again."
        : message;
    }
    if (response.status === 401) await clearSessionAndRedirect();
    throw new ApiError(message, response.status, code);
  }
  return response.json() as Promise<T>;
}

export async function progressSocket(analysisId: string): Promise<{ url: string; protocols: string[] }> {
  const token = getSession()?.access_token;
  if (!token) throw new ApiError("Your session has expired. Please sign in again.", 401);
  const base = API_URL
    ? API_URL.replace(/^http/, "ws")
    : `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}`;
  return { url: `${base}/ws/progress/${analysisId}`, protocols: ["bearer", token] };
}
