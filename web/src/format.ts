export function formatMs(value: number): string {
  if (!Number.isFinite(value) || value < 0) return "—";
  if (value >= 1000) return `${(value / 1000).toFixed(2)} s`;
  if (value >= 10) return `${value.toFixed(1)} ms`;
  return `${value.toFixed(2)} ms`;
}

export function share(part: number, total: number): number {
  if (total <= 0) return 0;
  return Math.max(0, Math.min(1, part / total));
}

export function percent(part: number, total: number): string {
  return `${(share(part, total) * 100).toFixed(1)}%`;
}

export function statusClass(code: string | number): string {
  const value = Number(code);
  if (value >= 500) return "status-5xx";
  if (value >= 400) return "status-4xx";
  if (value >= 300) return "status-3xx";
  return "status-2xx";
}

export function clampWeight(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(100, Math.round(value)));
}

export function breakerTone(state: string): "ok" | "warn" | "danger" {
  if (state === "closed") return "ok";
  if (state === "half-open") return "warn";
  return "danger";
}

export function formatUptime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) return `${hours}h ${minutes}m`;
  if (minutes > 0) return `${minutes}m ${secs}s`;
  return `${secs}s`;
}
