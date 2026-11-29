from datetime import datetime

from fastmcp import Client
from fastmcp.exceptions import ToolError
import httpx
import pytest

from qatar_mcp.execution import GuardedClient
from qatar_mcp.registry import load
from qatar_mcp.server import build


@pytest.mark.parametrize(
    ("upstream", "code"),
    [
        (401, "upstream_http"),
        (403, "upstream_http"),
        (429, "upstream_http"),
        (302, "upstream_http"),
        ("timeout", "timeout"),
        ("large", "response_too_large"),
    ],
)
async def test_runtime_errors(frozen, upstream, code):
    calls = []

    def handler(request):
        calls.append(request)
        if upstream == "timeout":
            raise httpx.ReadTimeout("secret connection detail")
        if upstream == "large":
            return httpx.Response(200, content=b"x" * 65_000)
        return httpx.Response(
            upstream,
            headers={
                "Retry-After": "120",
                "Location": "https://169.254.169.254/",
            },
            json={"secret": "upstream body"},
        )

    async with Client(
        build(frozen, True, {"sample_tenders": httpx.MockTransport(handler)})
    ) as client:
        reply = await client.call_tool("sample_tenders_lookup", {"limit": 3})
        assert reply.structured_content["error"]["code"] == code
        assert "secret" not in str(reply.structured_content)
        assert len(calls) == 1
        if upstream in {401, 403, 429}:
            reply = await client.call_tool("sample_tenders_lookup", {"limit": 3})
            assert reply.structured_content["error"]["code"] == "provider_paused"
            assert len(calls) == 1


async def test_route_header_and_cache_guards(frozen):
    catalog, _, _ = load(frozen, True)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200, json={"value": 1}, headers={"Set-Cookie": "secret=should-not-forward"}
        )

    async with GuardedClient(
        catalog["providers"][0], httpx.MockTransport(handler)
    ) as guard:
        for target in (
            "https://example.com/openapi.json",
            "https://evil.example/v1/tenders",
            "https://example.com/v1/tenders/%2Fadmin",
        ):
            blocked = await guard.send(httpx.Request("GET", target))
            assert blocked.json()["error"]["code"] == "request_policy"
        url = "https://example.com/v1/tenders?limit=2"
        headers = {
            "Authorization": "Bearer secret",
            "Cookie": "token=secret",
            "Host": "evil.example",
        }
        first = await guard.send(httpx.Request("GET", url, headers=headers))
        cached = await guard.send(httpx.Request("GET", url))
        await guard.send(httpx.Request("GET", "https://example.com/v1/status"))
    assert len(calls) == 2
    for request in calls:
        assert request.headers["host"] == "example.com"
        assert (
            "authorization" not in request.headers and "cookie" not in request.headers
        )
    before = first.json()["provenance"]
    after = cached.json()["provenance"]
    assert before["status"] == "synthetic" and after["status"] == "cached"
    assert before["retrieved_at"] == after["retrieved_at"]
    assert datetime.fromisoformat(before["retrieved_at"]).tzinfo is not None


async def test_input_policy(frozen):
    catalog, _, _ = load(frozen, True)
    tender = next(
        o["tool_name"]
        for o in catalog["providers"][0]["operations"]
        if o["path"] == "/tenders/{id}"
    )

    def forbidden(_request):
        pytest.fail("Unsafe arguments reached the upstream")

    async with Client(
        build(frozen, True, {"sample_tenders": httpx.MockTransport(forbidden)})
    ) as client:
        for args in (
            {"id": "../status"},
            {"id": "https://example.net"},
            {"id": "ok", "lang": "unknown"},
            {"id": "ok", "url": "https://example.org"},
        ):
            with pytest.raises(ToolError):
                await client.call_tool(tender, args)
        with pytest.raises(ToolError):
            await client.call_tool("sample_tenders_lookup", {"limit": 100})


async def test_provider_circuit_breaker(frozen):
    catalog, _, _ = load(frozen, True)
    provider = dict(catalog["providers"][0], failure_limit=2)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503)

    async with GuardedClient(provider, httpx.MockTransport(handler)) as guard:
        for _ in range(2):
            result = await guard.send(
                httpx.Request("GET", "https://example.com/v1/status")
            )
            assert result.json()["error"]["status"] == 503
        result = await guard.send(httpx.Request("GET", "https://example.com/v1/status"))
        assert result.json()["error"]["code"] == "provider_paused"
        assert len(calls) == 2


async def test_public_transport_rejects_private_dns_before_connection(monkeypatch):
    import asyncio
    import socket

    from qatar_mcp.execution import PublicTransport

    async def dns(_host, _port, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", dns)
    async with PublicTransport() as transport:
        with pytest.raises(ValueError, match="Public DNS"):
            await transport.handle_async_request(
                httpx.Request("GET", "https://example.com/status")
            )
