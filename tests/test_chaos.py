"""Deterministic fault-injection behaviour."""

from __future__ import annotations

import random

from chaos_proxy.chaos import ChaosInjector


def test_latency_rule_injects_delay(make_rule) -> None:
    rule = make_rule(kind="latency", latency_ms=120, jitter_ms=0)
    injector = ChaosInjector([rule], rng=random.Random(1))
    injection = injector.evaluate("/api/orders")
    assert injection.latency_ms == 120
    assert injection.rule == rule.name


def test_status_rule_returns_configured_code(make_rule) -> None:
    rule = make_rule(kind="status", status=429)
    injection = ChaosInjector([rule]).evaluate("/api/orders")
    assert injection.status == 429


def test_reset_rule_flags_connection_reset(make_rule) -> None:
    rule = make_rule(kind="reset")
    assert ChaosInjector([rule]).evaluate("/api/orders").reset is True


def test_non_matching_path_is_untouched(make_rule) -> None:
    rule = make_rule(path_pattern="/payments/.*")
    injection = ChaosInjector([rule]).evaluate("/api/orders")
    assert injection.status is None and injection.latency_ms == 0


def test_disabled_rule_is_ignored(make_rule) -> None:
    rule = make_rule(enabled=False)
    assert ChaosInjector([rule]).evaluate("/api/orders").status is None


def test_zero_probability_never_fires(make_rule) -> None:
    rule = make_rule(probability=0.0)
    injector = ChaosInjector([rule], rng=random.Random(7))
    assert all(injector.evaluate("/api/orders").status is None for _ in range(50))


def test_first_matching_rule_wins(make_rule) -> None:
    first = make_rule(name="first", kind="status", status=503)
    second = make_rule(name="second", kind="status", status=500)
    injection = ChaosInjector([first, second]).evaluate("/api/orders")
    assert injection.status == 503
    assert injection.rule == "first"


def test_corrupt_flips_bytes_but_preserves_length() -> None:
    body = b'{"ok": true, "value": 42}'
    injector = ChaosInjector(rng=random.Random(3))
    corrupted = injector.corrupt(body, 0.5)
    assert len(corrupted) == len(body)
    assert corrupted != body


def test_corrupt_ratio_one_flips_every_byte_exactly_once() -> None:
    body = bytes(range(64))
    injector = ChaosInjector(rng=random.Random(5))
    corrupted = injector.corrupt(body, 1.0)
    assert all(left ^ right == 0xFF for left, right in zip(body, corrupted, strict=True))


def test_corrupt_ratio_half_flips_exactly_half() -> None:
    body = bytes(100)
    injector = ChaosInjector(rng=random.Random(9))
    corrupted = injector.corrupt(body, 0.5)
    changed = sum(1 for left, right in zip(body, corrupted, strict=True) if left != right)
    assert changed == 50
