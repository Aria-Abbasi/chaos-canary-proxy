"""Shared fixtures for the chaos-canary-proxy suite."""

from __future__ import annotations

import random
from typing import Any

import pytest
from chaos_proxy.models import ChaosRule, ProxyConfig, Upstream


class FakeRequest:
    """Minimal stand-in exposing only what select_upstream reads."""

    def __init__(self, headers: dict[str, str] | None = None) -> None:
        self.headers = headers or {}


@pytest.fixture
def config() -> ProxyConfig:
    return ProxyConfig(
        stable=Upstream("v1", "http://127.0.0.1:9001"),
        canary=Upstream("v2", "http://127.0.0.1:9002"),
        canary_weight=10.0,
    )


@pytest.fixture
def rng() -> random.Random:
    return random.Random(2023)


@pytest.fixture
def make_rule():
    def _make(**overrides: Any) -> ChaosRule:
        values: dict[str, Any] = {
            "name": "rule",
            "path_pattern": "/api/.*",
            "kind": "status",
            "probability": 1.0,
            "status": 503,
        }
        values.update(overrides)
        return ChaosRule(**values)

    return _make
