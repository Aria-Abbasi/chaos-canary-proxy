"""Configuration and telemetry data models."""

from __future__ import annotations

import re
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from re import Pattern


class ConfigError(ValueError):
    """Raised when a proxy configuration is invalid."""


@dataclass(frozen=True, slots=True)
class Upstream:
    name: str
    base_url: str

    def __post_init__(self) -> None:
        if not self.base_url.startswith(("http://", "https://")):
            raise ConfigError(f"upstream {self.name!r} must be an http(s) URL")
        if self.base_url.endswith("/"):
            object.__setattr__(self, "base_url", self.base_url.rstrip("/"))


@dataclass(frozen=True, slots=True)
class ChaosRule:
    name: str
    path_pattern: str
    kind: str
    probability: float = 1.0
    latency_ms: float = 0.0
    jitter_ms: float = 0.0
    status: int = 503
    corrupt_ratio: float = 0.5
    enabled: bool = True

    def __post_init__(self) -> None:
        if self.kind not in {"latency", "status", "reset", "corrupt"}:
            raise ConfigError(f"unknown chaos kind {self.kind!r}")
        if not 0.0 <= self.probability <= 1.0:
            raise ConfigError("chaos probability must be within [0, 1]")
        if self.latency_ms < 0 or self.jitter_ms < 0:
            raise ConfigError("latency and jitter must be non-negative")
        if not 400 <= self.status <= 599:
            raise ConfigError("status must be an error status code (400-599)")
        if not 0.0 <= self.corrupt_ratio <= 1.0:
            raise ConfigError("corrupt_ratio must be within [0, 1]")
        try:
            re.compile(self.path_pattern)
        except re.error as exc:
            raise ConfigError(f"invalid path regex {self.path_pattern!r}: {exc}") from exc

    @property
    def compiled(self) -> Pattern[str]:
        return re.compile(self.path_pattern)


@dataclass(slots=True)
class ProxyConfig:
    stable: Upstream = field(default_factory=lambda: Upstream("v1", "http://127.0.0.1:9001"))
    canary: Upstream = field(default_factory=lambda: Upstream("v2", "http://127.0.0.1:9002"))
    canary_weight: float = 10.0
    chaos: list[ChaosRule] = field(default_factory=list)
    breaker_threshold: float = 0.5
    breaker_window_seconds: float = 10.0
    breaker_min_requests: int = 8
    breaker_cooldown_seconds: float = 5.0
    upstream_timeout: float = 5.0

    def validate(self) -> None:
        if not 0.0 <= self.canary_weight <= 100.0:
            raise ConfigError("canary_weight must be within [0, 100]")
        if not 0.0 < self.breaker_threshold <= 1.0:
            raise ConfigError("breaker_threshold must be within (0, 1]")
        if self.breaker_min_requests < 1:
            raise ConfigError("breaker_min_requests must be positive")
        if self.breaker_window_seconds <= 0 or self.breaker_cooldown_seconds <= 0:
            raise ConfigError("breaker windows must be positive")
        names = [rule.name for rule in self.chaos]
        if len(names) != len(set(names)):
            raise ConfigError("chaos rule names must be unique")

    def to_dict(self) -> dict[str, object]:
        return {
            "stable": {"name": self.stable.name, "url": self.stable.base_url},
            "canary": {"name": self.canary.name, "url": self.canary.base_url},
            "canary_weight": self.canary_weight,
            "breaker": {
                "threshold": self.breaker_threshold,
                "window_seconds": self.breaker_window_seconds,
                "min_requests": self.breaker_min_requests,
                "cooldown_seconds": self.breaker_cooldown_seconds,
            },
            "chaos": [
                {
                    "name": rule.name,
                    "path_pattern": rule.path_pattern,
                    "kind": rule.kind,
                    "probability": rule.probability,
                    "latency_ms": rule.latency_ms,
                    "jitter_ms": rule.jitter_ms,
                    "status": rule.status,
                    "corrupt_ratio": rule.corrupt_ratio,
                    "enabled": rule.enabled,
                }
                for rule in self.chaos
            ],
        }


@dataclass(frozen=True, slots=True)
class Injection:
    latency_ms: float = 0.0
    status: int | None = None
    reset: bool = False
    corrupt_ratio: float = 0.0
    rule: str | None = None


@dataclass(slots=True)
class UpstreamMetrics:
    name: str
    latencies: deque[float] = field(default_factory=lambda: deque(maxlen=2048))
    statuses: Counter[int] = field(default_factory=Counter)
    successes: int = 0
    failures: int = 0

    def record(self, status: int, latency_ms: float) -> None:
        self.statuses[status] += 1
        self.latencies.append(latency_ms)
        if 200 <= status < 400:
            self.successes += 1
        else:
            self.failures += 1

    def percentile(self, value: float) -> float:
        if not self.latencies:
            return 0.0
        ordered = sorted(self.latencies)
        index = min(len(ordered) - 1, max(0, round((value / 100.0) * (len(ordered) - 1))))
        return round(ordered[index], 2)

    def snapshot(self) -> dict[str, object]:
        return {
            "name": self.name,
            "requests": self.successes + self.failures,
            "successes": self.successes,
            "failures": self.failures,
            "p50_ms": self.percentile(50),
            "p95_ms": self.percentile(95),
            "p99_ms": self.percentile(99),
            "statuses": {str(code): count for code, count in sorted(self.statuses.items())},
        }


@dataclass(slots=True)
class CircuitBreaker:
    """Rolling-window breaker for the canary upstream."""

    threshold: float = 0.5
    window_seconds: float = 10.0
    min_requests: int = 8
    cooldown_seconds: float = 5.0
    _events: deque[tuple[float, bool]] = field(default_factory=deque)
    _opened_at: float | None = None
    _clock: callable = time.monotonic

    def record(self, ok: bool) -> None:
        now = self._clock()
        self._events.append((now, ok))
        self._prune(now)
        if self._opened_at is not None and now - self._opened_at >= self.cooldown_seconds:
            if ok:
                self._opened_at = None
                self._events.clear()
            else:
                self._opened_at = now

    def _prune(self, now: float) -> None:
        while self._events and now - self._events[0][0] > self.window_seconds:
            self._events.popleft()

    def state(self) -> str:
        now = self._clock()
        self._prune(now)
        if self._opened_at is not None:
            if now - self._opened_at >= self.cooldown_seconds:
                return "half-open"
            return "open"
        if len(self._events) >= self.min_requests:
            failures = sum(1 for _, ok in self._events if not ok)
            if failures / len(self._events) > self.threshold:
                self._opened_at = now
                return "open"
        return "closed"

    def allow_canary(self) -> bool:
        return self.state() != "open"

    def reset(self) -> None:
        self._events.clear()
        self._opened_at = None

    def snapshot(self) -> dict[str, object]:
        now = self._clock()
        self._prune(now)
        failures = sum(1 for _, ok in self._events if not ok)
        return {
            "state": self.state(),
            "window_requests": len(self._events),
            "window_failures": failures,
            "error_rate": round(failures / len(self._events), 4) if self._events else 0.0,
            "threshold": self.threshold,
        }
