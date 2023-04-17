"""Two tiny demo upstreams used by docker-compose and manual experiments."""

from __future__ import annotations

import asyncio
import os
import time

from aiohttp import web


def build(name: str, version: str) -> web.Application:
    app = web.Application()
    started = time.time()

    async def index(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "service": name,
                "version": version,
                "path": request.path,
                "query": dict(request.query),
                "uptime_seconds": round(time.time() - started, 2),
            }
        )

    async def work(request: web.Request) -> web.Response:
        delay = float(request.query.get("ms", "50")) / 1000.0
        await asyncio.sleep(min(delay, 5.0))
        return web.json_response({"service": name, "version": version, "slept_ms": delay * 1000})

    async def fail(request: web.Request) -> web.Response:
        status = int(request.query.get("status", "500"))
        return web.json_response({"service": name, "version": version, "error": "injected"}, status=status)

    async def health(request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "service": name, "version": version})

    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    app.router.add_get("/work", work)
    app.router.add_get("/fail", fail)
    app.router.add_route("*", "/{tail:.*}", index)
    return app


def main() -> None:
    name = os.environ.get("SERVICE_NAME", "demo")
    version = os.environ.get("SERVICE_VERSION", "v1")
    port = int(os.environ.get("PORT", "9001"))
    web.run_app(build(name, version), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
