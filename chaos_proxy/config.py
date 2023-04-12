"""Environment-driven proxy configuration."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .models import ChaosRule, ConfigError, ProxyConfig, Upstream


def _float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def parse_rule(payload: Mapping[str, Any]) -> ChaosRule:
    try:
        return ChaosRule(
            name=str(payload["name"]),
            path_pattern=str(payload["path_pattern"]),
            kind=str(payload["kind"]),
            probability=float(payload.get("probability", 1.0)),
            latency_ms=float(payload.get("latency_ms", 0.0)),
            jitter_ms=float(payload.get("jitter_ms", 0.0)),
            status=int(payload.get("status", 503)),
            corrupt_ratio=float(payload.get("corrupt_ratio", 0.5)),
            enabled=bool(payload.get("enabled", True)),
        )
    except KeyError as exc:
        raise ConfigError(f"chaos rule is missing field {exc.args[0]!r}") from exc


def load_rules(env: Mapping[str, str]) -> list[ChaosRule]:
    path = env.get("CHAOS_RULES_FILE", "").strip()
    inline = env.get("CHAOS_RULES", "").strip()
    if path:
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"cannot read CHAOS_RULES_FILE: {exc}") from exc
    elif inline:
        try:
            payload = json.loads(inline)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"CHAOS_RULES is not valid JSON: {exc}") from exc
    else:
        return []
    if not isinstance(payload, list):
        raise ConfigError("chaos rules must be a JSON array")
    rules: list[ChaosRule] = []
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise ConfigError(f"chaos rule {index} must be an object")
        rules.append(parse_rule(item))
    return rules


def load_config(env: Mapping[str, str] | None = None) -> ProxyConfig:
    environ = env if env is not None else os.environ
    config = ProxyConfig(
        stable=Upstream("v1", environ.get("STABLE_URL", "http://127.0.0.1:9001")),
        canary=Upstream("v2", environ.get("CANARY_URL", "http://127.0.0.1:9002")),
        canary_weight=_float(environ, "CANARY_WEIGHT", 10.0),
        chaos=load_rules(environ),
        breaker_threshold=_float(environ, "BREAKER_THRESHOLD", 0.5),
        breaker_window_seconds=_float(environ, "BREAKER_WINDOW_SECONDS", 10.0),
        breaker_min_requests=_int(environ, "BREAKER_MIN_REQUESTS", 8),
        breaker_cooldown_seconds=_float(environ, "BREAKER_COOLDOWN_SECONDS", 5.0),
        upstream_timeout=_float(environ, "UPSTREAM_TIMEOUT", 5.0),
    )
    config.validate()
    return config
