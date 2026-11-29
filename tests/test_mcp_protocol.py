import inspect

from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
import httpx
import pytest

from qatar_mcp.registry import load
from qatar_mcp.server import build


def test_pinned_fastmcp_interface():
    assert {"openapi_spec", "client", "route_maps"} <= inspect.signature(
        FastMCP.from_openapi
    ).parameters.keys()
    assert "prefix" in inspect.signature(FastMCP.mount).parameters


async def test_sdk_protocol(frozen):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "title": "Synthetic tender",
                "url": "https://example.com/synthetic-tender",
            },
        )

    transports = {"sample_tenders": httpx.MockTransport(handler)}
    catalog, _, manifest = load(frozen, True)
    expected = {entry["name"]: entry["inputSchema"] for entry in manifest}
    tender = next(
        o for o in catalog["providers"][0]["operations"] if o["path"] == "/tenders/{id}"
    )
    assert expected[tender["tool_name"]]["required"] == ["id"]
    assert set(expected[tender["tool_name"]]["properties"]) == {"id", "lang"}
    assert set(expected) == {
        "sample_tenders_lookup",
        tender["tool_name"],
        "sample_tenders_get_status",
        "sample_programs_lookup",
    }
    for attempt in range(2):
        async with Client(build(frozen, True, transports)) as client:
            assert client.initialize_result.serverInfo.name == "Qatar Opportunity MCP"
            for _ in range(2):
                # Use the SDK session directly to check the protocol cursor.
                page = await client.session.list_tools()
                tools = list(page.tools)
                while page.nextCursor:
                    page = await client.session.list_tools(cursor=page.nextCursor)
                    tools.extend(page.tools)
                assert {
                    t.name: t.inputSchema
                    for t in tools
                    if t.name not in {"opportunity_sources", "opportunity_search"}
                } == expected
                assert len(tools) == 6
            assert len(calls) == attempt
            diagnostic = await client.call_tool("opportunity_sources")
            assert diagnostic.structured_content["fixture"]
            result = await client.call_tool(
                tender["tool_name"], {"id": "Q-1", "lang": "ar"}
            )
            assert result.structured_content["data"]["title"] == "Synthetic tender"
            provenance = result.structured_content["provenance"]
            assert provenance["status"] == "synthetic"
            assert provenance["original_urls"] == [
                "https://example.com/synthetic-tender"
            ]
            assert provenance["request"] == "https://example.com/v1/tenders/Q-1"
            assert calls[-1].method == "GET"
            assert str(calls[-1].url) == "https://example.com/v1/tenders/Q-1?lang=ar"
            with pytest.raises(ToolError):
                await client.call_tool("sample_tenders_post_write", {})
    assert len(calls) == 2


async def test_streamable_http_route(frozen):
    from fastmcp.client.transports import StreamableHttpTransport

    app = build(frozen, True).http_app(
        path="/mcp",
        transport="streamable-http",
        stateless_http=True,
        json_response=True,
    )

    def http_client(**kwargs):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), **kwargs)

    transport = StreamableHttpTransport(
        "http://testserver/mcp", httpx_client_factory=http_client
    )
    async with app.router.lifespan_context(app), Client(transport, timeout=5) as client:
        assert len(await client.list_tools()) == 6
        result = await client.call_tool("sample_programs_lookup", {"q": "AI"})
        assert result.structured_content["provenance"]["status"] == "synthetic"
        assert result.structured_content["provenance"]["original_urls"] == [
            "https://example.org/synthetic-pilot",
        ]


async def test_opportunity_prompt_tracks_enabled_catalog(frozen):
    async with Client(build(frozen, True)) as client:
        response = await client.get_prompt(
            "opportunity_workflow", {"objective": "Assess a Qatar AI pilot"}
        )
        prompt = response.messages[0].content.text
        assert "Assess a Qatar AI pilot" in prompt
        assert "Fixture mode: True" in prompt
        assert all(tool.name in prompt for tool in await client.list_tools())
        assert "sample_tenders_post_write" not in prompt
        assert "sample_tenders_get_secret" not in prompt
    assert "sample_programs_lookup" in (frozen / "opportunity-prompt.md").read_text()


async def test_opportunity_search_protocol_with_disabled_sources(frozen):
    async with Client(build(frozen, True), timeout=5) as client:
        result = await client.call_tool("opportunity_search", {"query": "gaming"})
        payload = result.structured_content
        assert payload["query"]["original"] == "gaming"
        assert payload["actionable_opportunities"] == []
        assert payload["calls"] == 0
        assert len(payload["skipped_sources"]) == 2
