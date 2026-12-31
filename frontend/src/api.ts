import type { Report, RunState, RunResponse } from "./types";

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

export type AnalyzeResponse = Partial<RunResponse> & { run_id: string; state: RunState; stage: string };

async function readError(response: Response): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body?.detail === "string") return body.detail;
    if (Array.isArray(body?.detail)) {
      return body.detail.map((d: { msg?: string }) => d.msg ?? "Invalid input").join(". ");
    }
  } catch {
    // fall through
  }
  return `Request failed with status ${response.status}.`;
}

export async function startAnalysis(pdf: File, repoUrl: string): Promise<AnalyzeResponse> {
  const form = new FormData();
  form.append("pdf", pdf, pdf.name);
  form.append("repo_url", repoUrl.trim());
  const response = await fetch(`${API_BASE_URL}/api/analyze`, { method: "POST", body: form });
  if (!response.ok) throw new Error(await readError(response));
  return response.json();
}

export async function fetchRun(runId: string): Promise<RunResponse> {
  const response = await fetch(`${API_BASE_URL}/api/runs/${runId}`);
  if (!response.ok) throw new Error(await readError(response));
  return response.json();
}

export async function fetchReport(runId: string): Promise<Report> {
  const response = await fetch(`${API_BASE_URL}/api/runs/${runId}/report`);
  if (!response.ok) throw new Error(await readError(response));
  return response.json();
}

/** Mirrors backend parse_versioned_url rules for instant feedback. */
export function validateRepoUrl(value: string): string | null {
  const url = value.trim();
  if (!url) return null;
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return "That is not a full URL yet.";
  }
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    return "Use an https:// GitHub URL.";
  }
  if (parsed.hostname.toLowerCase() !== "github.com" && parsed.hostname.toLowerCase() !== "www.github.com") {
    return "Only github.com repository URLs are accepted.";
  }
  const parts = parsed.pathname.replace(/^\/+|\/+$/g, "").split("/");
  if (parts.length !== 4 || parts[2] !== "tree" || parts.some((p) => !p)) {
    return "Expected https://github.com/<owner>/<repo>/tree/<commit>. Branch names like main are not accepted.";
  }
  if (!/^[A-Za-z0-9._-]+$/.test(parts[3])) {
    return "The commit part contains characters that are not allowed.";
  }
  return null;
}

export function isRepoUrlComplete(value: string): boolean {
  const url = value.trim();
  if (!url || validateRepoUrl(url) !== null) return false;
  try {
    const parts = new URL(url).pathname.replace(/^\/+|\/+$/g, "").split("/");
    return parts.length === 4 && parts[2] === "tree";
  } catch {
    return false;
  }
}
