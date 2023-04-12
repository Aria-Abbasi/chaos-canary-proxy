"""Traffic selection, HTTP proxying, and WebSocket relay."""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
from collections.abc import Mapping

import aiohttp
from aiohttp import ClientTimeout, web
from multidict import CIMultiDict

from .chaos import ChaosInjector
from .metrics import MetricsRegistry
from .models import CircuitBreaker, ProxyConfig, Upstream

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "proxy-connection",
}

STICKY_HEADER = "x-canary-group"
STICKY_COOKIE = "canary_group"


def parse_sticky(value: str | None, config: ProxyConfig) -> Upstream | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in {config.stable.name, "stable", "v1"}:
        return config.stable
    if normalized in {config.canary.name, "canary", "v2"}:
        return config.canary
    return None


def cookie_value(cookie_header: str | None, name: str) -> str | None:
    if not cookie_header:
        return None
    for part in cookie_header.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return None


def select_upstream(
    request: web.Request,
    config: ProxyConfig,
    breaker: CircuitBreaker,
    rng: random.Random,
) -> Upstream:
    header_choice = parse_sticky(request.headers.get(STICKY_HEADER), config)
    if header_choice is not None:
        return header_choice
    cookie_choice = parse_sticky(cookie_value(request.headers.get("cookie"), STICKY_COOKIE), config)
    if cookie_choice is not None:
        return cookie_choice
    if config.canary_weight <= 0:
        return config.stable
    if not breaker.allow_canary():
        return config.stable
    if config.canary_weight >= 100:
        return config.canary
    return config.canary if rng.uniform(0.0, 100.0) < config.canary_weight else config.stable


def _connection_tokens(headers: Mapping[str, str]) -> set[str]:
    raw = headers.get("connection", "")
    return {token.strip().lower() for token in raw.split(",") if token.strip()}


def forward_headers(request: web.Request) -> CIMultiDict[str]:
    excluded = HOP_BY_HOP | _connection_tokens(request.headers) | {"proxy-connection"}
    headers: CIMultiDict[str] = CIMultiDict()
    for key, value in request.headers.items():
        if key.lower() in excluded:
            continue
        headers.add(key, value)
    peer = request.remote or "unknown"
    existing = ", ".join(headers.getall("X-Forwarded-For", []))
    headers["X-Forwarded-For"] = f"{existing}, {peer}" if existing else peer
    headers["X-Forwarded-Proto"] = request.scheme
    headers["X-Forwarded-Host"] = request.host or ""
    return headers


def response_headers(upstream: Mapping[str, str]) -> CIMultiDict[str]:
    excluded = HOP_BY_HOP | _connection_tokens(upstream)
    headers: CIMultiDict[str] = CIMultiDict()
    for key, value in upstream.items():
        if key.lower() in excluded:
            continue
        headers.add(key, value)
    return headers


class ProxyService:
    def __init__(
        self,
        config: ProxyConfig,
        session: aiohttp.ClientSession,
        breaker: CircuitBreaker,
        metrics: MetricsRegistry,
        injector: ChaosInjector,
        rng: random.Random | None = None,
    ) -> None:
        self.config = config
        self.session = session
        self.breaker = breaker
        self.metrics = metrics
        self.injector = injector
        self.rng = rng or random.Random()
        self.started_at = time.time()

    async def handle(self, request: web.Request) -> web.StreamResponse:
        path = request.match_info.get("path", "")
        injection = self.injector.evaluate("/" + path)

        if injection.reset:
            if request.transport is not None:
                request.transport.close()
            raise web.HTTPBadGateway(text="upstream connection reset by chaos rule")

        if injection.latency_ms:
            await asyncio.sleep(injection.latency_ms / 1000.0)

        if injection.status is not None:
            return web.json_response(
                {"error": "chaos_injected", "rule": injection.rule, "status": injection.status},
                status=injection.status,
                headers={"X-Chaos-Rule": injection.rule or ""},
            )

        upstream = select_upstream(request, self.config, self.breaker, self.rng)
        target = f"{upstream.base_url}/{path}"
        if request.query_string:
            target += f"?{request.query_string}"

        body = await request.read()
        headers = forward_headers(request)
        started = time.perf_counter()
        status = 502

        try:
            timeout = ClientTimeout(total=self.config.upstream_timeout)
            async with self.session.request(
                request.method,
                target,
                headers=headers,
                data=body,
                timeout=timeout,
                allow_redirects=False,
            ) as upstream_response:
                status = upstream_response.status
                out_headers = response_headers(upstream_response.headers)
                out_headers["X-Canary-Upstream"] = upstream.name
                if injection.rule:
                    out_headers["X-Chaos-Rule"] = injection.rule
                if injection.corrupt_ratio > 0:
                    payload = await upstream_response.read()
                    payload = self.injector.corrupt(payload, injection.corrupt_ratio)
                    response: web.StreamResponse = web.Response(
                        status=status,
                        body=payload,
                        headers=out_headers,
                    )
                else:
                    response = web.StreamResponse(status=status, headers=out_headers)
                    await response.prepare(request)
                    async for chunk in upstream_response.content.iter_chunked(65536):
                        await response.write(chunk)
                    await response.write_eof()
                latency_ms = (time.perf_counter() - started) * 1000.0
                self.metrics.record(upstream.name, status, latency_ms)
                if upstream.name == self.config.canary.name:
                    self.breaker.record(200 <= status < 500)
                return response
        except (TimeoutError, aiohttp.ClientError) as exc:
            latency_ms = (time.perf_counter() - started) * 1000.0
            self.metrics.record(upstream.name, 502, latency_ms)
            if upstream.name == self.config.canary.name:
                self.breaker.record(False)
            return web.json_response(
                {"error": "upstream_unavailable", "upstream": upstream.name, "detail": str(exc)},
                status=502,
            )

    async def handle_websocket(self, request: web.Request) -> web.WebSocketResponse:
        path = request.match_info.get("path", "")
        upstream = select_upstream(request, self.config, self.breaker, self.rng)
        scheme = "wss" if upstream.base_url.startswith("https") else "ws"
        host = upstream.base_url.split("://", 1)[1]
        target = f"{scheme}://{host}/{path}"
        if request.query_string:
            target += f"?{request.query_string}"

        client = web.WebSocketResponse()
        await client.prepare(request)
        try:
            async with self.session.ws_connect(target, heartbeat=30) as server:
                async def pump(
                    source: aiohttp.ClientWebSocketResponse,
                    sink: aiohttp.ClientWebSocketResponse,
                ) -> None:
                    while True:
                        message = await source.receive()
                        if message.type == aiohttp.WSMsgType.TEXT:
                            await sink.send_str(message.data)
                        elif message.type == aiohttp.WSMsgType.BINARY:
                            await sink.send_bytes(message.data)
                        elif message.type == aiohttp.WSMsgType.CLOSE:
                            await sink.close(code=message.data or 1000, message=message.extra or b"")
                            return
                        elif message.type == aiohttp.WSMsgType.ERROR:
                            await sink.close(code=1011, message=b"upstream websocket error")
                            return
                        elif message.type in {aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED}:
                            return

                tasks = [
                    asyncio.create_task(pump(client, server)),
                    asyncio.create_task(pump(server, client)),
                ]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    with contextlib.suppress(Exception):
                        task.result()
        except (TimeoutError, aiohttp.ClientError):
            await client.close(code=1011, message=b"upstream unavailable")
        return client
