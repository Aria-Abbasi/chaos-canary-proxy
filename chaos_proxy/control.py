"""Control-plane REST API and SSE telemetry stream."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time

import aiohttp
from aiohttp import web

from .chaos import ChaosInjector
from .config import parse_rule
from .metrics import MetricsRegistry
from .models import CircuitBreaker, ConfigError, ProxyConfig, Upstream


def _service(request: web.Request):
    return request.app["service"]


def _snapshot(app: web.Application) -> dict[str, object]:
    config: ProxyConfig = app["config"]
    breaker: CircuitBreaker = app["breaker"]
    metrics: MetricsRegistry = app["metrics"]
    return {
        "timestamp": time.time(),
        "config": config.to_dict(),
        "breaker": breaker.snapshot(),
        "metrics": metrics.snapshot(),
    }


async def health(request: web.Request) -> web.Response:
    config: ProxyConfig = request.app["config"]
    return web.json_response(
        {
            "status": "ok",
            "version": request.app["version"],
            "uptime_seconds": round(time.time() - request.app["started_at"], 2),
            "canary_weight": config.canary_weight,
            "chaos_rules": len(config.chaos),
        }
    )


async def get_config(request: web.Request) -> web.Response:
    return web.json_response(request.app["config"].to_dict())


async def put_config(request: web.Request) -> web.Response:
    app = request.app
    try:
        payload = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(payload, dict):
        return web.json_response({"error": "payload must be an object"}, status=400)
    current: ProxyConfig = app["config"]
    try:
        weight = float(payload.get("canary_weight", current.canary_weight))
        chaos_payload = payload.get("chaos")
        rules = current.chaos
        if chaos_payload is not None:
            if not isinstance(chaos_payload, list):
                raise ConfigError("chaos must be an array")
            rules = []
            for index, item in enumerate(chaos_payload):
                if not isinstance(item, dict):
                    raise ConfigError(f"chaos rule {index} must be an object")
                rules.append(parse_rule(item))
        stable_url = payload.get("stable_url")
        canary_url = payload.get("canary_url")
        updated = ProxyConfig(
            stable=Upstream("v1", stable_url) if isinstance(stable_url, str) else current.stable,
            canary=Upstream("v2", canary_url) if isinstance(canary_url, str) else current.canary,
            canary_weight=weight,
            chaos=rules,
            breaker_threshold=current.breaker_threshold,
            breaker_window_seconds=current.breaker_window_seconds,
            breaker_min_requests=current.breaker_min_requests,
            breaker_cooldown_seconds=current.breaker_cooldown_seconds,
            upstream_timeout=current.upstream_timeout,
        )
        updated.validate()
    except (ConfigError, TypeError, ValueError) as exc:
        return web.json_response({"error": str(exc)}, status=422)

    app["config"] = updated
    app["service"].config = updated
    injector: ChaosInjector = app["injector"]
    injector.replace(updated.chaos)
    return web.json_response(updated.to_dict())


async def get_metrics(request: web.Request) -> web.Response:
    return web.json_response(_snapshot(request.app))


async def reset_breaker(request: web.Request) -> web.Response:
    breaker: CircuitBreaker = request.app["breaker"]
    breaker.reset()
    return web.json_response({"status": "reset", "breaker": breaker.snapshot()})


async def stream(request: web.Request) -> web.StreamResponse:
    headers = {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }
    origin = request.headers.get("Origin")
    if origin:
        headers["Access-Control-Allow-Origin"] = origin
        headers["Vary"] = "Origin"
    response = web.StreamResponse(headers=headers)
    await response.prepare(request)
    try:
        while True:
            payload = json.dumps(_snapshot(request.app))
            await response.write(f"data: {payload}\n\n".encode())
            await asyncio.sleep(1.0)
    except (ConnectionResetError, asyncio.CancelledError):
        return response
    finally:
        with contextlib.suppress(ConnectionResetError, aiohttp.ClientConnectionResetError):
            await response.write_eof()
