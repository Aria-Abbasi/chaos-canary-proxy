"""Application factory wiring the data plane and control plane."""

from __future__ import annotations

import random
import time

import aiohttp
from aiohttp import web

from .chaos import ChaosInjector
from .config import load_config
from .control import get_config, get_metrics, health, put_config, reset_breaker, stream
from .metrics import MetricsRegistry
from .models import CircuitBreaker, ProxyConfig
from .router import ProxyService

VERSION = "0.1.0"


CONTROL_ROUTES = {"/api/health", "/api/config", "/api/metrics", "/api/stream", "/api/breaker/reset"}


@web.middleware
async def cors_middleware(request: web.Request, handler):
    if request.path not in CONTROL_ROUTES:
        return await handler(request)
    origin = request.headers.get("Origin")
    if request.method == "OPTIONS":
        response: web.StreamResponse = web.Response(status=204)
    else:
        response = await handler(request)
    if origin:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "content-type, authorization"
    return response


def create_app(config: ProxyConfig | None = None, rng: random.Random | None = None) -> web.Application:
    resolved = config or load_config()
    resolved.validate()
    app = web.Application(client_max_size=16 * 1024 * 1024, middlewares=[cors_middleware])
    app["config"] = resolved
    app["version"] = VERSION
    app["started_at"] = time.time()
    app["breaker"] = CircuitBreaker(
        threshold=resolved.breaker_threshold,
        window_seconds=resolved.breaker_window_seconds,
        min_requests=resolved.breaker_min_requests,
        cooldown_seconds=resolved.breaker_cooldown_seconds,
    )
    app["metrics"] = MetricsRegistry((resolved.stable.name, resolved.canary.name))
    app["injector"] = ChaosInjector(resolved.chaos, rng=rng)

    async def startup(application: web.Application) -> None:
        session = aiohttp.ClientSession(auto_decompress=False)
        application["session"] = session
        application["service"] = ProxyService(
            application["config"],
            session,
            application["breaker"],
            application["metrics"],
            application["injector"],
            rng=rng,
        )

    async def cleanup(application: web.Application) -> None:
        await application["session"].close()

    app.on_startup.append(startup)
    app.on_cleanup.append(cleanup)

    app.router.add_get("/api/health", health)
    app.router.add_get("/api/config", get_config)
    app.router.add_put("/api/config", put_config)
    app.router.add_get("/api/metrics", get_metrics)
    app.router.add_post("/api/breaker/reset", reset_breaker)
    app.router.add_get("/api/stream", stream)
    app.router.add_get("/ws/{path:.*}", lambda request: request.app["service"].handle_websocket(request))
    app.router.add_route("*", "/{path:.*}", lambda request: request.app["service"].handle(request))
    return app


def main() -> None:
    import os

    port = int(os.environ.get("PROXY_PORT", "8080"))
    web.run_app(create_app(), host=os.environ.get("PROXY_HOST", "127.0.0.1"), port=port)


if __name__ == "__main__":
    main()
