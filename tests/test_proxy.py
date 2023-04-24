"""End-to-end proxy behaviour with real aiohttp upstreams."""

from __future__ import annotations

import asyncio
import json
import time

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from chaos_proxy.app import create_app
from chaos_proxy.models import ChaosRule, ProxyConfig, Upstream

pytestmark = pytest.mark.asyncio


async def _upstream(name: str) -> TestClient:
    app = web.Application()

    async def hello(request: web.Request) -> web.Response:
        return web.json_response({"upstream": name, "path": request.path})

    async def fail(request: web.Request) -> web.Response:
        return web.json_response({"upstream": name, "error": "boom"}, status=500)

    async def slow(request: web.Request) -> web.Response:
        await asyncio.sleep(0.05)
        return web.json_response({"upstream": name})

    async def echo(request: web.Request) -> web.Response:
        body = await request.read()
        return web.json_response({"upstream": name, "body": body.decode(), "method": request.method})

    async def cookies(request: web.Request) -> web.Response:
        response = web.json_response({"upstream": name})
        response.headers.add("Set-Cookie", "a=1; Path=/")
        response.headers.add("Set-Cookie", "b=2; Path=/")
        return response

    async def gzipped(request: web.Request) -> web.Response:
        import gzip

        payload = gzip.compress(b'{"compressed": true}')
        return web.Response(body=payload, headers={"Content-Encoding": "gzip", "Content-Type": "application/json"})

    async def options(request: web.Request) -> web.Response:
        return web.Response(status=204, headers={"X-Upstream-Options": "yes"})

    async def websocket(request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        message = await socket.receive()
        if message.type == aiohttp.WSMsgType.TEXT and message.data == "bye":
            await socket.close(code=4002, message=b"upstream bye")
        else:
            await socket.send_str("welcome")
        return socket

    app.router.add_route("OPTIONS", "/{tail:.*}", options)
    app.router.add_get("/ws", websocket)
    app.router.add_get("/cookies", cookies)
    app.router.add_get("/gzip", gzipped)
    app.router.add_get("/hello", hello)
    app.router.add_get("/fail", fail)
    app.router.add_get("/slow", slow)
    app.router.add_route("*", "/echo", echo)
    client = TestClient(TestServer(app))
    await client.start_server()
    return client


@pytest.fixture
async def upstreams():
    stable = await _upstream("v1")
    canary = await _upstream("v2")
    yield stable, canary
    await stable.close()
    await canary.close()


async def _proxy(stable: TestClient, canary: TestClient, **overrides) -> TestClient:
    config = ProxyConfig(
        stable=Upstream("v1", f"http://127.0.0.1:{stable.server.port}"),
        canary=Upstream("v2", f"http://127.0.0.1:{canary.server.port}"),
        canary_weight=overrides.pop("canary_weight", 0.0),
        **overrides,
    )
    config.validate()
    client = TestClient(TestServer(create_app(config)))
    await client.start_server()
    return client


async def test_proxies_to_stable_by_default(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.get("/hello")
        assert response.status == 200
        payload = await response.json()
        assert payload["upstream"] == "v1"
        assert response.headers["X-Canary-Upstream"] == "v1"
    finally:
        await proxy.close()


async def test_header_sticky_routes_to_canary(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.get("/hello", headers={"X-Canary-Group": "v2"})
        assert (await response.json())["upstream"] == "v2"
        assert response.headers["X-Canary-Upstream"] == "v2"
    finally:
        await proxy.close()


async def test_cookie_sticky_routes_to_canary(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.get("/hello", headers={"Cookie": "canary_group=v2"})
        assert (await response.json())["upstream"] == "v2"
    finally:
        await proxy.close()


async def test_chaos_status_injection(upstreams) -> None:
    stable, canary = upstreams
    rule = ChaosRule(name="fail-burst", path_pattern="/hello", kind="status", status=503)
    proxy = await _proxy(stable, canary, chaos=[rule])
    try:
        response = await proxy.get("/hello")
        assert response.status == 503
        payload = await response.json()
        assert payload["error"] == "chaos_injected"
        assert response.headers["X-Chaos-Rule"] == "fail-burst"
    finally:
        await proxy.close()


async def test_chaos_latency_injection(upstreams) -> None:
    stable, canary = upstreams
    rule = ChaosRule(name="slow", path_pattern="/slow", kind="latency", latency_ms=150)
    proxy = await _proxy(stable, canary, chaos=[rule])
    try:
        started = time.perf_counter()
        response = await proxy.get("/slow")
        elapsed = time.perf_counter() - started
        assert response.status == 200
        assert elapsed >= 0.14
    finally:
        await proxy.close()


async def test_chaos_body_corruption(upstreams) -> None:
    stable, canary = upstreams
    rule = ChaosRule(name="corrupt", path_pattern="/hello", kind="corrupt", corrupt_ratio=1.0)
    proxy = await _proxy(stable, canary, chaos=[rule])
    try:
        response = await proxy.get("/hello")
        raw = await response.read()
        assert response.status == 200
        assert response.headers["X-Chaos-Rule"] == "corrupt"
        assert b"upstream" not in raw
    finally:
        await proxy.close()


async def test_upstream_error_status_is_preserved(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.get("/fail")
        assert response.status == 500
        assert (await response.json())["error"] == "boom"
    finally:
        await proxy.close()


async def test_request_body_and_method_are_forwarded(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.post("/echo", data=b"payload")
        payload = await response.json()
        assert payload["method"] == "POST"
        assert payload["body"] == "payload"
    finally:
        await proxy.close()


async def test_control_plane_updates_weight_and_rules(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        initial = await (await proxy.get("/api/config")).json()
        assert initial["canary_weight"] == 0.0

        updated = await proxy.put(
            "/api/config",
            json={
                "canary_weight": 100,
                "chaos": [
                    {
                        "name": "maintenance",
                        "path_pattern": "/hello",
                        "kind": "status",
                        "status": 429,
                        "probability": 1.0,
                    }
                ],
            },
        )
        assert updated.status == 200
        payload = await updated.json()
        assert payload["canary_weight"] == 100
        assert payload["chaos"][0]["status"] == 429

        response = await proxy.get("/hello")
        assert response.status == 429
    finally:
        await proxy.close()


async def test_invalid_config_update_is_rejected(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.put("/api/config", json={"canary_weight": 500})
        assert response.status == 422
        assert "canary_weight" in (await response.json())["error"]
    finally:
        await proxy.close()


async def test_metrics_report_both_upstreams(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        await proxy.get("/hello")
        await proxy.get("/hello", headers={"X-Canary-Group": "v2"})
        metrics = await (await proxy.get("/api/metrics")).json()
        assert metrics["metrics"]["v1"]["requests"] == 1
        assert metrics["metrics"]["v2"]["requests"] == 1
        assert metrics["metrics"]["v2"]["p50_ms"] >= 0
        assert "state" in metrics["breaker"]
    finally:
        await proxy.close()


async def test_multiple_set_cookie_headers_are_preserved(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.get("/cookies")
        cookies = response.headers.getall("Set-Cookie")
        assert any(cookie.startswith("a=1") for cookie in cookies)
        assert any(cookie.startswith("b=2") for cookie in cookies)
    finally:
        await proxy.close()


async def test_gzip_response_is_forwarded_intact(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.get("/gzip")
        assert response.headers["Content-Encoding"] == "gzip"
        payload = await response.json()
        assert payload == {"compressed": True}
    finally:
        await proxy.close()


async def test_chaos_config_rejects_non_object_rules(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.put("/api/config", json={"chaos": [42]})
        assert response.status == 422
    finally:
        await proxy.close()


async def test_breaker_fails_over_to_stable(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary, canary_weight=100.0)
    try:
        for _ in range(8):
            response = await proxy.get("/fail")
            assert response.status == 500
        metrics = await (await proxy.get("/api/metrics")).json()
        assert metrics["breaker"]["state"] in {"open", "half-open"}
        response = await proxy.get("/hello")
        assert (await response.json())["upstream"] == "v1"
        assert response.headers["X-Canary-Upstream"] == "v1"
    finally:
        await proxy.close()


async def test_websocket_close_code_is_relayed(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        async with proxy.ws_connect("/ws/ws") as socket:
            await socket.send_str("bye")
            message = await asyncio.wait_for(socket.receive(), timeout=3)
            assert message.type == aiohttp.WSMsgType.CLOSE
            assert message.data == 4002
            assert message.extra in (b"upstream bye", "upstream bye")
    finally:
        await proxy.close()


async def test_data_plane_options_is_forwarded(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.options("/anything")
        assert response.status == 204
        assert response.headers["X-Upstream-Options"] == "yes"
    finally:
        await proxy.close()


async def test_data_plane_options_under_api_prefix_is_forwarded(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.options("/api/orders")
        assert response.status == 204
        assert response.headers["X-Upstream-Options"] == "yes"
    finally:
        await proxy.close()


async def test_sse_stream_has_cors_headers(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.get("/api/stream", headers={"Origin": "http://localhost:5173"})
        assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:5173"
        response.close()
    finally:
        await proxy.close()


async def test_sse_stream_emits_snapshot(upstreams) -> None:
    stable, canary = upstreams
    proxy = await _proxy(stable, canary)
    try:
        response = await proxy.get("/api/stream")
        assert response.headers["Content-Type"].startswith("text/event-stream")
        chunk = await asyncio.wait_for(response.content.readline(), timeout=3)
        assert chunk.startswith(b"data: ")
        payload = json.loads(chunk[len(b"data: "):])
        assert "metrics" in payload
        response.close()
    finally:
        await proxy.close()
