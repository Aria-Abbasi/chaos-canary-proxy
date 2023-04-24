"""Weighted canary selection, stickiness, and breaker fallback."""

from __future__ import annotations

import random

from chaos_proxy.models import CircuitBreaker
from chaos_proxy.router import cookie_value, parse_sticky, select_upstream

from tests.conftest import FakeRequest


def test_weighted_split_is_statistically_close(config) -> None:
    rng = random.Random(42)
    canary = 0
    total = 20000
    for _ in range(total):
        if select_upstream(FakeRequest(), config, CircuitBreaker(), rng).name == "v2":
            canary += 1
    share = canary / total
    assert 0.085 <= share <= 0.115, share


def test_zero_weight_never_selects_canary(config) -> None:
    config.canary_weight = 0.0
    rng = random.Random(1)
    assert all(select_upstream(FakeRequest(), config, CircuitBreaker(), rng).name == "v1" for _ in range(200))


def test_full_weight_selects_canary(config) -> None:
    config.canary_weight = 100.0
    rng = random.Random(1)
    assert all(select_upstream(FakeRequest(), config, CircuitBreaker(), rng).name == "v2" for _ in range(50))


def test_header_pins_group(config) -> None:
    rng = random.Random(1)
    assert select_upstream(FakeRequest({"x-canary-group": "v2"}), config, CircuitBreaker(), rng).name == "v2"
    assert select_upstream(FakeRequest({"x-canary-group": "stable"}), config, CircuitBreaker(), rng).name == "v1"


def test_cookie_pins_group(config) -> None:
    rng = random.Random(1)
    request = FakeRequest({"cookie": "theme=dark; canary_group=v2"})
    assert select_upstream(request, config, CircuitBreaker(), rng).name == "v2"


def test_open_breaker_forces_stable(config) -> None:
    breaker = CircuitBreaker(threshold=0.5, min_requests=2)
    breaker.record(False)
    breaker.record(False)
    assert breaker.state() == "open"
    rng = random.Random(1)
    assert all(select_upstream(FakeRequest(), config, breaker, rng).name == "v1" for _ in range(100))


def test_parse_sticky_ignores_unknown_values(config) -> None:
    assert parse_sticky("blue", config) is None
    assert parse_sticky(None, config) is None


def test_cookie_value_parsing() -> None:
    assert cookie_value("a=1; canary_group=v2; b=2", "canary_group") == "v2"
    assert cookie_value("a=1", "canary_group") is None
    assert cookie_value(None, "canary_group") is None
