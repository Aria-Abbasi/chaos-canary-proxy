import { useCallback, useEffect, useMemo, useState } from "react";

import {
  API_BASE,
  ChaosRule,
  Snapshot,
  fetchSnapshot,
  resetBreaker,
  updateWeight,
} from "./api";
import {
  breakerTone,
  clampWeight,
  formatMs,
  formatUptime,
  percent,
  share,
  statusClass,
} from "./format";

const REFRESH_MS = 4000;

function StatusBars({ metrics }: { metrics: Snapshot["metrics"][string] }) {
  const entries = Object.entries(metrics.statuses);
  const total = entries.reduce((sum, [, count]) => sum + count, 0);
  if (total === 0) return <p className="muted">No traffic yet.</p>;
  return (
    <div className="bars">
      {entries.map(([code, count]) => (
        <div className="bar-row" key={code}>
          <span className={`code ${statusClass(code)}`}>{code}</span>
          <div className="bar-track">
            <div className={`bar-fill ${statusClass(code)}`} style={{ width: `${share(count, total) * 100}%` }} />
          </div>
          <span className="muted">{count} · {percent(count, total)}</span>
        </div>
      ))}
    </div>
  );
}

function MetricCard({ title, value, hint }: { title: string; value: string; hint?: string }) {
  return (
    <div className="metric">
      <span className="metric-title">{title}</span>
      <strong>{value}</strong>
      {hint ? <span className="muted">{hint}</span> : null}
    </div>
  );
}

export default function App() {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [weight, setWeight] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [live, setLive] = useState(false);
  const [uptime, setUptime] = useState(0);

  const load = useCallback(async () => {
    try {
      const next = await fetchSnapshot();
      setSnapshot(next);
      setError("");
      setLoading(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "cannot reach the proxy");
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  useEffect(() => {
    const started = Date.now();
    const timer = setInterval(() => setUptime((Date.now() - started) / 1000), 1000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    let source: EventSource | null = null;
    try {
      source = new EventSource(`${API_BASE}/api/stream`);
      source.onopen = () => setLive(true);
      source.onerror = () => setLive(false);
      source.onmessage = (event: MessageEvent<string>) => {
        try {
          setSnapshot(JSON.parse(event.data) as Snapshot);
          setError("");
        } catch {
          setLive(false);
        }
      };
    } catch {
      setLive(false);
    }
    return () => source?.close();
  }, []);

  useEffect(() => {
    if (snapshot && !dirty) setWeight(snapshot.config.canary_weight);
  }, [snapshot, dirty]);

  const applyWeight = async () => {
    if (!snapshot) return;
    setSaving(true);
    try {
      await updateWeight(clampWeight(weight), snapshot.config.chaos);
      setDirty(false);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "could not update traffic split");
    } finally {
      setSaving(false);
    }
  };

  const toggleRule = async (rule: ChaosRule) => {
    if (!snapshot) return;
    const chaos = snapshot.config.chaos.map((item) =>
      item.name === rule.name ? { ...item, enabled: !item.enabled } : item,
    );
    try {
      await updateWeight(snapshot.config.canary_weight, chaos);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "could not update chaos rules");
    }
  };

  const onResetBreaker = async () => {
    try {
      await resetBreaker();
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "could not reset the breaker");
    }
  };

  const upstreams = useMemo(() => {
    if (!snapshot) return [];
    return [snapshot.config.stable.name, snapshot.config.canary.name]
      .map((name) => snapshot.metrics[name])
      .filter(Boolean);
  }, [snapshot]);

  if (loading && !snapshot) {
    return (
      <main className="shell">
        <div className="skeleton" aria-busy="true">Connecting to the control plane…</div>
      </main>
    );
  }

  return (
    <main className="shell">
      <header className="topbar">
        <div>
          <h1>Chaos Canary Control Plane</h1>
          <p className="muted">
            {snapshot ? `${snapshot.config.stable.url} → ${snapshot.config.canary.url}` : API_BASE}
          </p>
        </div>
        <div className="badges">
          <span className={`pill ${live ? "ok" : "warn"}`}>{live ? "live SSE" : "polling"}</span>
          <span className="pill">uptime {formatUptime(uptime)}</span>
          {snapshot ? (
            <span className={`pill ${breakerTone(snapshot.breaker.state)}`}>
              breaker {snapshot.breaker.state}
            </span>
          ) : null}
        </div>
      </header>

      {error ? (
        <div className="error" role="alert">
          {error}
          <button type="button" className="link" onClick={() => void load()}>retry</button>
        </div>
      ) : null}

      {snapshot ? (
        <>
          <section className="panel split">
            <div>
              <div className="panel-head">
                <h2>Traffic split</h2>
                <span className="muted">{weight}% canary</span>
              </div>
              <input
                aria-label="Canary traffic percentage"
                type="range"
                min={0}
                max={100}
                step={1}
                value={weight}
                onChange={(event) => {
                  setDirty(true);
                  setWeight(Number(event.target.value));
                }}
              />
              <div className="split-labels">
                <span>stable {100 - weight}%</span>
                <span>canary {weight}%</span>
              </div>
              <div className="actions">
                <button type="button" disabled={!dirty || saving} onClick={() => void applyWeight()}>
                  {saving ? "Applying…" : "Apply split"}
                </button>
                <button type="button" className="ghost" onClick={() => void onResetBreaker()}>
                  Reset breaker
                </button>
              </div>
            </div>
            <div>
              <div className="panel-head">
                <h2>Breaker</h2>
                <span className={`pill ${breakerTone(snapshot.breaker.state)}`}>{snapshot.breaker.state}</span>
              </div>
              <p className="muted">
                {snapshot.breaker.window_failures} failures in {snapshot.breaker.window_requests} requests
                ({percent(snapshot.breaker.window_failures, snapshot.breaker.window_requests)} vs threshold{" "}
                {percent(snapshot.breaker.threshold, 1)})
              </p>
              <div className="breaker-track">
                <div
                  className={`breaker-fill ${breakerTone(snapshot.breaker.state)}`}
                  style={{ width: `${share(snapshot.breaker.window_failures, Math.max(1, snapshot.breaker.window_requests)) * 100}%` }}
                />
              </div>
            </div>
          </section>

          <section className="grid">
            {upstreams.map((metrics) => (
              <article className="panel" key={metrics.name}>
                <div className="panel-head">
                  <h2>{metrics.name}</h2>
                  <span className="muted">{metrics.requests} requests</span>
                </div>
                <div className="metrics">
                  <MetricCard title="p50" value={formatMs(metrics.p50_ms)} />
                  <MetricCard title="p95" value={formatMs(metrics.p95_ms)} />
                  <MetricCard title="p99" value={formatMs(metrics.p99_ms)} />
                  <MetricCard
                    title="errors"
                    value={percent(metrics.failures, metrics.requests)}
                    hint={`${metrics.failures} failed`}
                  />
                </div>
                <StatusBars metrics={metrics} />
              </article>
            ))}
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>Chaos rules</h2>
              <span className="muted">{snapshot.config.chaos.filter((rule) => rule.enabled).length} active</span>
            </div>
            {snapshot.config.chaos.length === 0 ? (
              <p className="muted">
                No rules configured. Add them to <code>CHAOS_RULES</code> or PUT <code>/api/config</code>.
              </p>
            ) : (
              <ul className="rules">
                {snapshot.config.chaos.map((rule) => (
                  <li key={rule.name}>
                    <div>
                      <strong>{rule.name}</strong>
                      <span className={`tag ${rule.enabled ? "ok" : "off"}`}>{rule.kind}</span>
                      <div className="muted">
                        <code>{rule.path_pattern}</code> · p={rule.probability}
                        {rule.kind === "latency" ? ` · ${rule.latency_ms}ms ±${rule.jitter_ms}` : null}
                        {rule.kind === "status" ? ` · HTTP ${rule.status}` : null}
                      </div>
                    </div>
                    <button type="button" className="ghost" onClick={() => void toggleRule(rule)}>
                      {rule.enabled ? "Disable" : "Enable"}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      ) : (
        <div className="skeleton">No snapshot yet.</div>
      )}
    </main>
  );
}
