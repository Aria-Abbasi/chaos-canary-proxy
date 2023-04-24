"""Configuration validation, metrics math, and the circuit breaker."""

from __future__ import annotations

import pytest
from chaos_proxy.metrics import MetricsRegistry
from chaos_proxy.models import (
    ChaosRule,
    CircuitBreaker,
    ConfigError,
    ProxyConfig,
    Upstream,
    UpstreamMetrics,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_upstream_requires_http_scheme() -> None:
    with pytest.raises(ConfigError):
        Upstream("v1", "ftp://example.test")


def test_upstream_strips_trailing_slash() -> None:
    assert Upstream("v1", "http://example.test/").base_url == "http://example.test"


def test_chaos_rule_rejects_bad_probability() -> None:
    with pytest.raises(ConfigError):
        ChaosRule(name="r", path_pattern="/x", kind="latency", probability=1.5)


def test_chaos_rule_rejects_unknown_kind() -> None:
    with pytest.raises(ConfigError):
        ChaosRule(name="r", path_pattern="/x", kind="explode")


def test_chaos_rule_rejects_invalid_regex() -> None:
    with pytest.raises(ConfigError):
        ChaosRule(name="r", path_pattern="([", kind="status")


def test_chaos_status_below_400_is_rejected() -> None:
    with pytest.raises(ConfigError):
        ChaosRule(name="r", path_pattern="/x", kind="status", status=100)


def test_config_rejects_duplicate_rule_names(make_rule) -> None:
    config = ProxyConfig(chaos=[make_rule(name="dup"), make_rule(name="dup")])
    with pytest.raises(ConfigError):
        config.validate()


def test_config_rejects_weight_out_of_range() -> None:
    with pytest.raises(ConfigError):
        ProxyConfig(canary_weight=101).validate()


def test_metrics_percentiles_and_status_counts() -> None:
    metrics = UpstreamMetrics("v2")
    for value in range(1, 101):
        metrics.record(200, float(value))
    metrics.record(503, 500.0)
    snapshot = metrics.snapshot()
    assert snapshot["requests"] == 101
    assert snapshot["successes"] == 100
    assert snapshot["failures"] == 1
    assert 49.0 <= snapshot["p50_ms"] <= 52.0
    assert 94.0 <= snapshot["p95_ms"] <= 97.0
    assert 99.0 <= snapshot["p99_ms"] <= 101.0
    assert snapshot["statuses"] == {"200": 100, "503": 1}


def test_metrics_registry_groups_upstreams() -> None:
    registry = MetricsRegistry(("v1", "v2"))
    registry.record("v1", 200, 10.0)
    registry.record("v2", 500, 20.0)
    snapshot = registry.snapshot()
    assert snapshot["v1"]["requests"] == 1
    assert snapshot["v2"]["failures"] == 1


def test_breaker_opens_after_error_threshold() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(threshold=0.5, min_requests=4, window_seconds=10, cooldown_seconds=5, _clock=clock)
    for _ in range(3):
        breaker.record(False)
    breaker.record(True)
    assert breaker.state() == "open"
    assert breaker.allow_canary() is False


def test_breaker_stays_closed_below_threshold() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(threshold=0.5, min_requests=4, window_seconds=10, cooldown_seconds=5, _clock=clock)
    for _ in range(3):
        breaker.record(True)
    breaker.record(False)
    assert breaker.state() == "closed"


def test_breaker_half_open_then_closed_after_cooldown() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(threshold=0.5, min_requests=2, window_seconds=10, cooldown_seconds=5, _clock=clock)
    breaker.record(False)
    breaker.record(False)
    assert breaker.state() == "open"
    clock.now += 6
    assert breaker.state() == "half-open"
    assert breaker.allow_canary() is True


def test_breaker_closes_after_clean_probe() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(threshold=0.5, min_requests=2, window_seconds=10, cooldown_seconds=5, _clock=clock)
    breaker.record(False)
    breaker.record(False)
    assert breaker.state() == "open"
    clock.now += 6
    assert breaker.state() == "half-open"
    breaker.record(True)
    assert breaker.state() == "closed"
    assert breaker.snapshot()["window_requests"] == 0


def test_breaker_reopens_after_failed_probe() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(threshold=0.5, min_requests=2, window_seconds=10, cooldown_seconds=5, _clock=clock)
    breaker.record(False)
    breaker.record(False)
    clock.now += 6
    breaker.record(False)
    assert breaker.state() == "open"
    clock.now += 6
    assert breaker.state() == "half-open"


def test_breaker_window_expires_old_events() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(threshold=0.5, min_requests=2, window_seconds=5, cooldown_seconds=5, _clock=clock)
    breaker.record(False)
    breaker.record(False)
    clock.now += 6
    assert breaker.snapshot()["window_requests"] == 0
