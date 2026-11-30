import type {
  ApiSettings, ClaimPosition, ClaimPreview, ClaimReview, ClaimReviewAbout, InvestigationInput, InvestigationJob, Report,
  ReportListItem, Review, ReviewVerdict,
} from "./types";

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
      else if (Array.isArray(body.detail)) detail = body.detail.map((item) => item.msg?.replace(/^Value error, /, "")).filter(Boolean).join(" ") || detail;
    } catch {
      // Keep the safe status message when the server does not return JSON.
    }
    throw new ApiError(detail, response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

const TERMINAL = new Set(["complete", "failed", "cancelled"]);

/**
 * Follow a job over server-sent events (fetch-based so the bearer token is sent),
 * falling back to polling when streaming is unavailable.
 */
async function followJob(settings: ApiSettings, id: string, onUpdate: (job: InvestigationJob) => void): Promise<InvestigationJob> {
  const headers = new Headers({ Accept: "text/event-stream" });
  if (settings.token) headers.set("Authorization", `Bearer ${settings.token}`);
  try {
    const response = await fetch(`${settings.baseUrl.replace(/\/$/, "")}/v1/investigation-jobs/${id}/events`, { headers });
    if (response.ok && response.body) {
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let boundary = buffer.indexOf("\n\n");
        while (boundary >= 0) {
          const chunk = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const data = chunk.split("\n").filter((line) => line.startsWith("data: ")).map((line) => line.slice(6)).join("");
          if (data) {
            const job = JSON.parse(data) as InvestigationJob;
            onUpdate(job);
            if (TERMINAL.has(job.status)) return job;
          }
          boundary = buffer.indexOf("\n\n");
        }
      }
    }
  } catch {
    // Streaming failed (proxy, network); poll instead.
  }
  for (;;) {
    const job = await request<InvestigationJob>(settings, `/v1/investigation-jobs/${id}`);
    onUpdate(job);
    if (TERMINAL.has(job.status)) return job;
    await new Promise((resolve) => window.setTimeout(resolve, 700));
  }
}

export const claimGraphApi = {
  health: (settings: ApiSettings) => request<{ status: string; live_configured: boolean }>(settings, "/health"),
  investigate: (settings: ApiSettings, input: InvestigationInput) =>
    request<Report>(settings, "/v1/investigations", { method: "POST", body: JSON.stringify(input) }),
  startInvestigation: (settings: ApiSettings, input: InvestigationInput) =>
    request<InvestigationJob>(settings, "/v1/investigation-jobs", { method: "POST", body: JSON.stringify(input) }),
  investigationJob: (settings: ApiSettings, id: string) =>
    request<InvestigationJob>(settings, `/v1/investigation-jobs/${id}`),
  followJob,
  cancelJob: (settings: ApiSettings, id: string) =>
    request<InvestigationJob>(settings, `/v1/investigation-jobs/${id}/cancel`, { method: "POST" }),
  claimPreview: (settings: ApiSettings, claim: string, context = "", approximateDate = "") =>
    request<ClaimPreview>(settings, "/v1/claim-preview", {
      method: "POST", body: JSON.stringify({ claim, context, approximate_date: approximateDate || null }),
    }),
  report: (settings: ApiSettings, id: string) => request<Report>(settings, `/v1/investigations/${id}`),
  deleteReport: (settings: ApiSettings, id: string) =>
    request<void>(settings, `/v1/investigations/${id}`, { method: "DELETE" }),
  reviews: (settings: ApiSettings, id: string) =>
    request<{ items: Review[] }>(settings, `/v1/investigations/${id}/reviews`),
  addReview: (settings: ApiSettings, id: string, review: { source: string; target: string; verdict: ReviewVerdict; label?: string | null; note?: string; reviewer?: string }) =>
    request<Review>(settings, `/v1/investigations/${id}/reviews`, { method: "POST", body: JSON.stringify(review) }),
  claimReviews: (settings: ApiSettings, id: string) =>
    request<{ items: ClaimReview[] }>(settings, `/v1/investigations/${id}/claim-reviews`),
  addClaimReview: (settings: ApiSettings, id: string, review: { url: string; about: ClaimReviewAbout; position?: ClaimPosition | null; note?: string }) =>
    request<ClaimReview>(settings, `/v1/investigations/${id}/claim-reviews`, { method: "POST", body: JSON.stringify(review) }),
  reports: (settings: ApiSettings) =>
    request<{ items: ReportListItem[] }>(settings, "/v1/investigations?limit=12&offset=0"),
};
