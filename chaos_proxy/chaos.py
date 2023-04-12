"""Deterministic, rule-based fault injection."""

from __future__ import annotations

import random
from collections.abc import Iterable, Sequence

from .models import ChaosRule, Injection


class ChaosInjector:
    """Evaluate chaos rules for a request path.

    The first enabled rule whose regex matches (and whose probability roll
    succeeds) wins. An injectable RNG keeps tests deterministic.
    """

    def __init__(self, rules: Sequence[ChaosRule] | None = None, rng: random.Random | None = None) -> None:
        self._rules = list(rules or [])
        self._rng = rng or random.Random()

    @property
    def rules(self) -> list[ChaosRule]:
        return list(self._rules)

    def replace(self, rules: Iterable[ChaosRule]) -> None:
        self._rules = list(rules)

    def evaluate(self, path: str) -> Injection:
        for rule in self._rules:
            if not rule.enabled or not rule.compiled.search(path):
                continue
            if rule.probability <= 0 or self._rng.random() >= rule.probability:
                continue
            if rule.kind == "latency":
                jitter = self._rng.uniform(0.0, rule.jitter_ms) if rule.jitter_ms else 0.0
                return Injection(latency_ms=rule.latency_ms + jitter, rule=rule.name)
            if rule.kind == "status":
                return Injection(status=rule.status, rule=rule.name)
            if rule.kind == "reset":
                return Injection(reset=True, rule=rule.name)
            if rule.kind == "corrupt":
                return Injection(corrupt_ratio=rule.corrupt_ratio, rule=rule.name)
        return Injection()

    def corrupt(self, body: bytes, ratio: float) -> bytes:
        if not body or ratio <= 0:
            return body
        payload = bytearray(body)
        count = min(len(payload), max(1, round(len(payload) * ratio)))
        for index in self._rng.sample(range(len(payload)), count):
            payload[index] ^= 0xFF
        return bytes(payload)
