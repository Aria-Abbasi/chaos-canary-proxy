"""Latency and status accounting for both upstreams."""

from __future__ import annotations

from .models import UpstreamMetrics


class MetricsRegistry:
    def __init__(self, names: tuple[str, str] = ("v1", "v2")) -> None:
        self._upstreams = {name: UpstreamMetrics(name) for name in names}

    def record(self, name: str, status: int, latency_ms: float) -> None:
        self._upstreams[name].record(status, latency_ms)

    def snapshot(self) -> dict[str, object]:
        return {name: metrics.snapshot() for name, metrics in self._upstreams.items()}
