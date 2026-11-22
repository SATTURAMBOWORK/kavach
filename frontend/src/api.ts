// All backend calls go through /api, which Vite proxies to FastAPI in dev.
import type { Lang } from "./i18n";
import { createSSEParser } from "./sse";

const API_BASE = "/api";

export type Label = "scam" | "suspicious" | "likely_safe" | "unsure";

export type RedFlag = { flag: string; evidence: string; source: string | null };

export type Verdict = {
  label: Label;
  confidence: number;
  scam_type: string | null;
  red_flags: RedFlag[];
  what_to_do: string[];
  language: Lang;
};

export type Check = { tool: string; input: string; ok: boolean; summary: string };

export type AnalyzeResponse = {
  case_id: string;
  intent: "analyse" | "recovery";
  verdict: Verdict;
  explanation: string;
  checks: Check[];
  // Present when the first verdict wasn't confident and Kavach chose extra checks itself.
  investigation?: { reason: string; checks: string[]; first_label: Label } | null;
};

export type Step = "reading" | "checking" | "checked" | "advisories" | "verdict" | "investigating";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

/** The app's own (translated) message for an error, or null to show the server's text. */
const ERROR_KEYS = {
  0: "offline",
  429: "errTooMany",
  502: "errAiDown",
  503: "errBusy",
  504: "errTimeout",
} as const;

export function errorKey(e: unknown): (typeof ERROR_KEYS)[keyof typeof ERROR_KEYS] | null {
  if (!(e instanceof ApiError)) return "offline";
  return ERROR_KEYS[e.status as keyof typeof ERROR_KEYS] ?? null;
}

async function errorFrom(resp: Response): Promise<ApiError> {
  let detail = `Request failed (${resp.status})`;
  try {
    const body = await resp.json();
    if (typeof body.detail === "string") detail = body.detail;
    else if (Array.isArray(body.detail) && body.detail[0]?.msg) detail = body.detail[0].msg;
  } catch {
    // not JSON; keep the generic message
  }
  return new ApiError(resp.status, detail);
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  let resp: Response;
  try {
    resp = await fetch(`${API_BASE}${path}`, init);
  } catch {
    throw new ApiError(0, "offline");
  }
  if (!resp.ok) throw await errorFrom(resp);
  return resp;
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  return (await send(path, init)).json();
}

function post<T>(path: string, body: unknown): Promise<T> {
  return json<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export type AnalyzeInput = { text: string; image?: File; audio?: File; lang: Lang };

export type StreamHandlers = {
  onStep: (step: Step) => void;
  onChecks: (checks: Check[]) => void;
  onVerdict: (result: AnalyzeResponse) => void;
  onExplanation: (piece: string) => void;
  onDone: (result: AnalyzeResponse) => void;
};

/** Runs /analyze/stream, calling the handlers as events arrive. Rejects with ApiError. */
export async function analyzeStream(
  input: AnalyzeInput,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const form = new FormData();
  if (input.text.trim()) form.append("text", input.text);
  if (input.image) form.append("image", input.image);
  if (input.audio) form.append("audio", input.audio);
  form.append("lang", input.lang);

  const resp = await send("/analyze/stream", { method: "POST", body: form, signal });
  if (!resp.body) throw new ApiError(0, "offline");

  let finished = false;
  let failure: ApiError | null = null;
  const feed = createSSEParser(({ event, data }) => {
    const payload = JSON.parse(data);
    if (event === "step") handlers.onStep(payload.step);
    else if (event === "checks") handlers.onChecks(payload);
    else if (event === "verdict") handlers.onVerdict(payload);
    else if (event === "explanation") handlers.onExplanation(payload.text);
    else if (event === "done") {
      finished = true;
      handlers.onDone(payload);
    } else if (event === "error") failure = new ApiError(payload.status, payload.detail);
  });

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      feed(decoder.decode(value, { stream: true }));
    }
  } catch {
    if (!signal?.aborted) throw new ApiError(0, "offline");
  }
  if (failure) throw failure;
  if (!finished && !signal?.aborted) throw new ApiError(0, "offline");
}

// --- recovery ---

export type Question = { key: string; text: string };
export type TimelineEntry = { when: string; what: string };

export type Drafts = {
  complaint_text: string;
  bank_letter: string | null;
  complaint_fields: Record<string, string>;
  timeline: TimelineEntry[];
};

export type RecoveryView = {
  case_id: string;
  status: "collecting" | "review" | "approved";
  language: Lang;
  immediate_steps: string[];
  question: Question | null;
  drafts: Drafts | null;
  notice: string;
};

const rec = (caseId: string) => `/cases/${encodeURIComponent(caseId)}/recovery`;

export const recovery = {
  start: (caseId: string, description: string, message: string, lang: Lang) =>
    post<RecoveryView>(`${rec(caseId)}/start`, {
      description,
      message: message.trim() || null,
      lang,
    }),
  reply: (caseId: string, body: { text?: string; skip?: boolean; finish?: boolean }) =>
    post<RecoveryView>(`${rec(caseId)}/reply`, body),
  get: (caseId: string) => json<RecoveryView>(rec(caseId)),
  approve: (caseId: string, complaint_text: string, bank_letter: string | null) =>
    post<RecoveryView>(`${rec(caseId)}/approve`, { complaint_text, bank_letter }),
  pdfUrl: (caseId: string) => `${API_BASE}${rec(caseId)}/pdf`,
  remove: (caseId: string) => send(rec(caseId), { method: "DELETE" }),
};

/** Random UUID v4. crypto.randomUUID only exists on HTTPS/localhost; this works everywhere. */
export function newCaseId(): string {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}
