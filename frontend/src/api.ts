// All backend calls go through /api, which Vite proxies to FastAPI in dev.
const API_BASE = "/api";

export type ReadyResponse = {
  status: "ready" | "not_ready";
  checks: Record<string, "ok" | "unavailable">;
};

export async function getReady(): Promise<ReadyResponse> {
  const resp = await fetch(`${API_BASE}/ready`);
  // /ready returns 503 with a JSON body when a dependency is down — still parse it.
  if (resp.status !== 200 && resp.status !== 503) {
    throw new Error(`API returned ${resp.status}`);
  }
  return resp.json();
}
