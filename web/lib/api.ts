// Calls to the ZeeNote API (api/main.py). The sign-in token is kept in this browser.

export const TOKEN = "zeenote-token";

export type Role = "Owner" | "Manager" | "Member";
export type Team = { id: number; name: string; role: Role };
export type Me = { email: string; name: string; owner: boolean; admin: boolean; teams: Team[]; company: string };
// message: why it failed or wasn't checked; where: the text it's about
export type RuleResult = { id: string; title: string; status: "PASS" | "FAIL" | "WARN" | "SKIP"; message?: string; where?: string };
// hint: a rule the draft failed, shown with nothing to answer. skipped: a hint about rules that couldn't be checked,
// which didn't fail. notice: a warning in the questions, such as a long day in the settings, with nothing to answer
export type Ask = { ask: string; items: string[]; hint?: boolean; skipped?: boolean; notice?: boolean };
export type Checked = { html: string; slack: string; points: string[]; asks: Ask[]; rules: RuleResult[]; summary: string };
export type Written = Checked & { notes: string; day: string; text: string; questions: string[] };
export type ReportRow = { id: number; day: string; team_id: number; team: string; text: string; created_at: string };
// author: who wrote it; mine: false for a report of a team you manage, which is read-only and without its notes
export type Report = ReportRow & { notes: string; html: string; slack: string; author: string; mine: boolean };
// A team's reports for one day, for its managers and the owner: who wrote one, who hasn't, and the last days with reports
export type TeamDay = {
  day: string;
  reports: { id: number; email: string; name: string; text: string; created_at: string }[];
  missing: { email: string; name: string; role: "Manager" | "Member" }[];
  days: { day: string; reports: number }[];
};
export type Rule = { id: string; check: string; title: string; enabled: boolean; question?: string; known_terms?: string[]; [option: string]: unknown };
// the team's format of the report: its section names and a few details (Layout in checker/writer.py)
export type Layout = { done: string; weekend: string; today: string; blockers: string; notes: string; icons: boolean; hours: boolean; links: boolean; greeting: boolean };
export type Template = { rules: Rule[]; layout: Layout };
// what each person sets for their reports in a team; the next report starts from the last one
export type MySettings = {
  reviewer: string;
  first_section: "Yesterday" | "Weekend";
  done_hours: number | null;
  plan_hours: number | null;
  repo: string;
  greeting: string;
};
export type SavedTemplate = Template & { can_edit: boolean; updated_at: string | null; updated_by: string | null };
// A team's GitHub App installation. available: ZeeNote has the App set up; repos: what it may read, or null when GitHub didn't answer
// choices: after signing in, when the app isn't installed where the person can see it (none) or is on several accounts
// A person's GitHub connection in a team. choices: after signing in, when the app isn't installed where they can see it
// (none) or is on several accounts
export type GitHubState = { available: boolean; install_url: string; authorize_url: string; connected: boolean; repos: string[] | null; choices?: { id: number; account: string }[] };

export class ApiError extends Error {
  // the message for each wrong field of a form, by the field's name
  constructor(message: string, readonly status: number, readonly fields: Record<string, string> = {}) {
    super(message);
  }
}

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN) ?? "";
  } catch {
    return "";
  }
}

export function setToken(token: string) {
  try {
    if (token) localStorage.setItem(TOKEN, token);
    else localStorage.removeItem(TOKEN);
  } catch {
    // a private window may block storage: the sign-in then lasts until the page is reloaded
  }
}

// Where the API is: Render for the team, set when the app is built (DEPLOY.md), or this computer's
export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

const TOO_LONG = "It took too long, maybe because the AI is slow right now. Your notes are kept, so try again.";

// Stopped by the person, as with Stop while the AI works: not an error to show
export const STOPPED = 499;

// timeout: in milliseconds, for the calls that wait for the AI. signal: to stop the call from the page
export async function api<T>(path: string, options: { method?: string; body?: unknown; timeout?: number; signal?: AbortSignal } = {}): Promise<T> {
  const stop = new AbortController();
  const timer = options.timeout ? setTimeout(() => stop.abort(), options.timeout) : undefined;
  options.signal?.addEventListener("abort", () => stop.abort(), { once: true });
  let response: Response;
  let data: unknown; // the API's JSON: the answer, or the error with its detail
  try {
    response = await fetch(`${API_URL}/api${path}`, {
      method: options.method ?? (options.body === undefined ? "GET" : "POST"),
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${getToken()}` },
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: stop.signal,
    });
    data = await response.json().catch(() => null);
  } catch {
    if (options.signal?.aborted) throw new ApiError("Stopped.", STOPPED);
    throw new ApiError(stop.signal.aborted ? TOO_LONG : "Can't reach the ZeeNote API. Is it running?", stop.signal.aborted ? 408 : 0);
  } finally {
    clearTimeout(timer);
  }
  // the AI calls (with a timeout) through a gateway that gave up waiting (504), or Cloudflare's own time-out (524)
  if (options.timeout && (response.status === 504 || response.status === 524)) throw new ApiError(TOO_LONG, response.status);
  if (response.status === 401 && path !== "/login" && typeof window !== "undefined") {
    // signed out, maybe in another tab: back to signing in, from any page
    setToken("");
    window.location.replace("/login");
  }
  if (!response.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    // FastAPI lists the wrong fields when the body doesn't fit
    const items: { loc?: unknown[]; msg: string }[] = Array.isArray(detail) ? detail : [];
    const text = (item: { msg: string }) => String(item.msg).replace(/^Value error, /, "");
    const message = typeof detail === "string" ? detail : items.length ? items.map(text).join(" ") : `Something went wrong (${response.status}).`;
    const fields = Object.fromEntries(items.filter((item) => item.loc && item.loc.length > 1).map((item) => [String(item.loc!.at(-1)), text(item)]));
    throw new ApiError(message, response.status, fields);
  }
  return data as T;
}
