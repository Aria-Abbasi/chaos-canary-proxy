# chaos-canary-proxy

A programmable reverse proxy for testing canary releases and failure modes. Route a
percentage of live traffic to a new version, pin specific clients with a header or cookie,
inject latency/errors/resets on matching paths, and watch the circuit breaker fail back to
stable automatically — with p50/p95/p99 telemetry streamed to a React control plane.

```
client ──▶ aiohttp proxy ──▶ weighted canary decision ──▶ v1 (stable)
                                   │                        v2 (canary)
                                   └── circuit breaker ─────┘
```

## Why

Canary deploys usually need a service mesh or a paid load balancer. This project is a
single-process, dependency-light data plane you can run next to your app to answer three
questions quickly:

1. **Does v2 break under real traffic?** Weighted routing with sticky overrides.
2. **What happens when it does?** A rolling-window breaker fails traffic back to v1.
3. **Can we reproduce the bad request?** Rule-based chaos injection on path regexes.

## Architecture

```mermaid
flowchart LR
    C[Client] --> P[aiohttp proxy]
    P --> I[Chaos injector]
    I -->|latency / status / reset| C
    I --> S{Select upstream}
    S -->|weight, sticky header/cookie| V1[v1 stable]
    S -->|canary weight| V2[v2 canary]
    S --> B[Circuit breaker]
    B -->|open: force stable| V1
    V1 --> M[Metrics registry]
    V2 --> M
    M --> API[Control API]
    API -->|REST + SSE| UI[React control plane]
    CFG[ProxyConfig] --> I
    CFG --> S
    API -->|hot reload| CFG
```

## Routing

For every request:

1. `X-Canary-Group: v1|v2` pins the upstream.
2. Otherwise the `canary_group` cookie pins it.
3. If the breaker is **open**, route to stable.
4. Otherwise draw `u ~ U(0, 100)`; route to canary when `u < canary_weight`.

Weights are percentages. The breaker records outcomes for the canary only; a response is
counted as a failure when the upstream status is `>= 500` or the connection fails.

### Circuit breaker

```
window = outcomes from the last BREAKER_WINDOW_SECONDS
if len(window) >= BREAKER_MIN_REQUESTS
   and failures / len(window) > BREAKER_THRESHOLD:
       state = OPEN
after BREAKER_COOLDOWN_SECONDS: state = HALF_OPEN (canary probes allowed)
```

`HALF_OPEN` is intentionally permissive: the next canary request is the probe. A clean
probe lets the rolling window drain back to `CLOSED`; repeated failures re-open the circuit.
The breaker is per-process and in-memory; a multi-replica deployment needs a shared store.

## Chaos injection

Rules are evaluated in order; the first enabled rule whose regex matches **and** whose
probability roll succeeds wins.

| Kind | Effect | Parameters |
| --- | --- | --- |
| `latency` | `await sleep((latency_ms + U(0, jitter_ms)) / 1000)` | `latency_ms`, `jitter_ms` |
| `status` | Short-circuit with a JSON error | `status` |
| `reset` | Close the TCP transport (client sees a reset) | — |
| `corrupt` | XOR random bytes in the upstream body | `corrupt_ratio` |

Example rule set (`CHAOS_RULES`):

```json
[
  {"name": "slow-checkout", "path_pattern": "/checkout/.*", "kind": "latency",
   "latency_ms": 250, "jitter_ms": 150, "probability": 0.3},
  {"name": "rate-limit", "path_pattern": "/api/.*", "kind": "status",
   "status": 429, "probability": 0.05},
  {"name": "corrupt-json", "path_pattern": "/catalog/.*", "kind": "corrupt",
   "corrupt_ratio": 0.02, "probability": 0.1}
]
```

## Quickstart

```bash
git clone https://github.com/Aria-Abbasi/chaos-canary-proxy.git
cd chaos-canary-proxy

make install        # .venv + dev dependencies
make test           # 54 pytest tests, no network
make run            # proxy on :8080

# terminals 2 and 3
python -m demo.upstreams   # v1 on :9001 (SERVICE_VERSION=v1)
PORT=9002 SERVICE_VERSION=v2 python -m demo.upstreams

# terminal 4
cd web && npm install && npm run dev   # control plane on :5173
```

Docker Compose starts v1, v2, the proxy, and the control plane with healthchecks:

```bash
docker compose up --build
# proxy        http://localhost:8080
# control UI   http://localhost:4173
```

## Control API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Liveness, version, uptime, active rule count |
| `GET` | `/api/config` | Current upstreams, weight, breaker config, chaos rules |
| `PUT` | `/api/config` | Hot-update weight/chaos (validated; 422 on bad input) |
| `GET` | `/api/metrics` | Per-upstream latency percentiles, statuses, breaker state |
| `POST` | `/api/breaker/reset` | Clear the breaker window |
| `GET` | `/api/stream` | SSE snapshot every second |

```bash
curl -X PUT localhost:8080/api/config \
  -H 'content-type: application/json' \
  -d '{"canary_weight": 25, "chaos": []}'

curl -s localhost:8080/api/metrics | jq '.metrics.v2 | {p50_ms, p95_ms, p99_ms}'
```

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `STABLE_URL` | `http://127.0.0.1:9001` | Stable upstream base URL |
| `CANARY_URL` | `http://127.0.0.1:9002` | Canary upstream base URL |
| `CANARY_WEIGHT` | `10` | Percentage of traffic to the canary (0–100) |
| `PROXY_HOST` | `127.0.0.1` | Bind address |
| `PROXY_PORT` | `8080` | Bind port |
| `BREAKER_THRESHOLD` | `0.5` | Error-rate threshold in `(0, 1]` |
| `BREAKER_WINDOW_SECONDS` | `10` | Rolling window size |
| `BREAKER_MIN_REQUESTS` | `8` | Minimum samples before opening |
| `BREAKER_COOLDOWN_SECONDS` | `5` | Time before half-open probes |
| `UPSTREAM_TIMEOUT` | `5` | Upstream request timeout (seconds) |
| `CHAOS_RULES` | `[]` | Inline JSON array of chaos rules |
| `CHAOS_RULES_FILE` | unset | Path to a JSON rule file (takes precedence) |
| `VITE_API_URL` | `http://localhost:8080` | Control-plane API base (web build) |

## Security and performance trade-offs

- **Header/cookie stickiness is client-controlled.** `X-Canary-Group` is an operator
  override, not an authentication signal. Do not expose it to untrusted clients unless
  pinning is intended.
- **Hop-by-hop headers are stripped** and `X-Forwarded-For/Proto/Host` are appended, but
  this is not a WAF: request smuggling defences belong in the fronting server.
- **Chaos rules are trusted config.** They can inject 4xx/5xx, reset connections, and corrupt
  bodies; the control API is unauthenticated by design for local use. Put it behind your
  ingress/auth proxy in shared environments.
- **Responses stream, requests buffer.** Response bodies stream in 64 KiB chunks; request
  bodies are read once (bounded by `client_max_size`) so they can be replayed to either
  upstream, and corrupt rules necessarily buffer the response.
- **In-memory metrics** keep the hot path allocation-light but are per-process and reset on
  restart. Scrape `/api/metrics` if you need history.
- **Percentiles are computed from a bounded reservoir** (2,048 samples per upstream) using
  nearest-rank selection; this is accurate for dashboards, not for billing.

## Tests

```bash
make test      # 54 pytest tests
make lint      # ruff
```

Coverage includes weighted-split statistics (20k draws, 8.5–11.5% for a 10% weight), header
and cookie stickiness, latency/status/corruption injection, breaker open/half-open/expiry,
proxy pass-through (status, headers, bodies, methods), control-plane hot reload and
validation, SSE framing, and metrics math. The web package adds 10 Vitest tests for the
formatting helpers used by the dashboard.

## Repository layout

```
chaos_proxy/
├── app.py        # application factory and routes
├── router.py     # upstream selection, HTTP proxy, WebSocket relay
├── chaos.py      # rule evaluation and body corruption
├── models.py     # config, metrics, circuit breaker
├── control.py    # REST + SSE control plane
├── metrics.py    # per-upstream registry
└── config.py     # environment parsing
demo/upstreams.py # two demo services (v1/v2)
web/              # React + Vite control plane
tests/            # pytest suites
```

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2024 Aria Abbasi.
