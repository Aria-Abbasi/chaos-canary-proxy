export interface UpstreamMetrics {
  name: string;
  requests: number;
  successes: number;
  failures: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
  statuses: Record<string, number>;
}

export interface ChaosRule {
  name: string;
  path_pattern: string;
  kind: "latency" | "status" | "reset" | "corrupt";
  probability: number;
  latency_ms: number;
  jitter_ms: number;
  status: number;
  corrupt_ratio: number;
  enabled: boolean;
}

export interface Breaker {
  state: "closed" | "open" | "half-open";
  window_requests: number;
  window_failures: number;
  error_rate: number;
  threshold: number;
}

export interface Snapshot {
  timestamp: number;
  config: {
    stable: { name: string; url: string };
    canary: { name: string; url: string };
    canary_weight: number;
    chaos: ChaosRule[];
  };
  breaker: Breaker;
  metrics: Record<string, UpstreamMetrics>;
}

export const API_BASE = (import.meta.env.VITE_API_URL ?? "http://localhost:8080").replace(/\/$/, "");

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const payload: unknown = await response.json();
      if (payload && typeof payload === "object" && "error" in payload) {
        detail = String((payload as { error: unknown }).error);
      }
    } catch {
      /* keep the status text */
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export function fetchSnapshot(): Promise<Snapshot> {
  return request<Snapshot>("/api/metrics");
}

export function updateWeight(weight: number, chaos: ChaosRule[]): Promise<unknown> {
  return request("/api/config", {
    method: "PUT",
    body: JSON.stringify({
      canary_weight: weight,
      chaos: chaos.map((rule) => ({ ...rule })),
    }),
  });
}

export function resetBreaker(): Promise<unknown> {
  return request("/api/breaker/reset", { method: "POST" });
}
