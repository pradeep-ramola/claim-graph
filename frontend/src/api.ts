import type { ApiSettings, InvestigationInput, InvestigationJob, Report, ReportListItem } from "./types";

const DEFAULT_BASE_URL = import.meta.env.VITE_CLAIMGRAPH_API_URL || "http://127.0.0.1:8000";
const DEFAULT_TOKEN = import.meta.env.VITE_CLAIMGRAPH_TOKEN || "";

export function initialSettings(): ApiSettings {
  return {
    baseUrl: localStorage.getItem("claimgraph.apiUrl") || DEFAULT_BASE_URL,
    token: sessionStorage.getItem("claimgraph.token") || DEFAULT_TOKEN,
  };
}

export function saveSettings(settings: ApiSettings) {
  localStorage.setItem("claimgraph.apiUrl", settings.baseUrl.replace(/\/$/, ""));
  if (settings.token) sessionStorage.setItem("claimgraph.token", settings.token);
  else sessionStorage.removeItem("claimgraph.token");
}

export class ApiError extends Error {
  constructor(message: string, public status?: number) {
    super(message);
  }
}

async function request<T>(settings: ApiSettings, path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  if (settings.token) headers.set("Authorization", `Bearer ${settings.token}`);

  let response: Response;
  try {
    response = await fetch(`${settings.baseUrl.replace(/\/$/, "")}${path}`, { ...init, headers });
  } catch {
    throw new ApiError("Could not reach ClaimGraph. Check that the API is running and the URL is correct.");
  }

  if (!response.ok) {
    let detail = `ClaimGraph returned HTTP ${response.status}.`;
    try {
      const body = await response.json() as { detail?: string | Array<{ msg?: string }> };
      if (typeof body.detail === "string") detail = body.detail;
      else if (Array.isArray(body.detail)) detail = body.detail.map((item) => item.msg).filter(Boolean).join(" ") || detail;
    } catch {
      // Keep the safe status message when the server does not return JSON.
    }
    throw new ApiError(detail, response.status);
  }
  return response.json() as Promise<T>;
}

export const claimGraphApi = {
  health: (settings: ApiSettings) => request<{ status: string; live_configured: boolean }>(settings, "/health"),
  investigate: (settings: ApiSettings, input: InvestigationInput) =>
    request<Report>(settings, "/v1/investigations", { method: "POST", body: JSON.stringify(input) }),
  startInvestigation: (settings: ApiSettings, input: InvestigationInput) =>
    request<InvestigationJob>(settings, "/v1/investigation-jobs", { method: "POST", body: JSON.stringify(input) }),
  investigationJob: (settings: ApiSettings, id: string) =>
    request<InvestigationJob>(settings, `/v1/investigation-jobs/${id}`),
  report: (settings: ApiSettings, id: string) => request<Report>(settings, `/v1/investigations/${id}`),
  reports: (settings: ApiSettings) =>
    request<{ items: ReportListItem[] }>(settings, "/v1/investigations?limit=12&offset=0"),
};
