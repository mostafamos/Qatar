import httpx
import pytest
import yaml

from qatar_mcp.discovery import discover, parse, Unsupported
from qatar_mcp.registry import load

from conftest import FIXTURES


async def test_freeze_refresh_and_failed_refresh(frozen, spec_requests, spec_transport):
    expected = [
        ("GET", "https://example.com/openapi.json"),
        ("GET", "https://example.org/openapi.yml"),
    ]
    assert spec_requests == expected
    await discover(None, frozen, fixture=True, transport=spec_transport)
    assert spec_requests == expected
    await discover(
        FIXTURES / "candidates.yml",
        frozen,
        fixture=True,
        transport=spec_transport,
        refresh=True,
    )
    assert spec_requests == expected * 2
    previous = (frozen / "registry.lock.json").read_bytes()
    denied = []

    def reject(request):
        denied.append(str(request.url))
        return httpx.Response(429, headers={"Retry-After": "30"})

    with pytest.raises(ValueError, match="kept previous registry"):
        await discover(
            FIXTURES / "candidates.yml",
            frozen,
            fixture=True,
            refresh=True,
            transport=httpx.MockTransport(reject),
        )
    assert denied == [url for _, url in expected]
    assert (frozen / "registry.lock.json").read_bytes() == previous
    load(frozen, fixture=True)


@pytest.mark.parametrize(
    ("document", "error"),
    [
        (b'{"swagger":"2.0","paths":{}}', Unsupported),
        (b'{"openapi":"3.1.0","paths":[]}', ValueError),
        (b"openapi: 3.1.0\ninfo: &info {}\npaths: *info", Unsupported),
    ],
)
def test_invalid_document(document, error):
    with pytest.raises(error):
        parse(document)


@pytest.mark.parametrize(
    ("status", "headers", "body", "outcome"),
    [
        (302, {"location": "https://example.net/spec.yml"}, b"", "error"),
        (403, {}, b"", "restricted"),
        (200, {"content-type": "text/html"}, b"<html></html>", "error"),
        (
            200,
            {"content-type": "application/json"},
            b'{"openapi":"3.1.0","info":{},"paths":{},"servers":[{"url":"https://127.0.0.1"}]}',
            "unsupported",
        ),
    ],
)
async def test_denied_discovery(tmp_path, status, headers, body, outcome):
    path = tmp_path / "candidates.yml"
    config = yaml.safe_load((FIXTURES / "candidates.yml").read_text())
    config["providers"] = config["providers"][:1]
    path.write_text(yaml.safe_dump(config))
    requests = []

    def respond(request):
        requests.append(str(request.url))
        return httpx.Response(status, headers=headers, content=body)

    catalog, manifest = await discover(
        path, tmp_path / "r", fixture=True, transport=httpx.MockTransport(respond)
    )
    assert not manifest
    assert catalog["providers"][0]["status"] == outcome
    assert requests == ["https://example.com/openapi.json"]


async def test_authorized_external_ref_is_frozen_and_refresh_preserves_it(tmp_path):
    config = yaml.safe_load((FIXTURES / "candidates.yml").read_text())
    config["providers"] = config["providers"][:1]
    provider = config["providers"][0]
    url = "https://example.com/schemas/shared.yml"
    provider["external_specs"] = [url]
    candidate_path = tmp_path / "candidates.yml"
    candidate_path.write_text(yaml.safe_dump(config))
    document = yaml.safe_load((FIXTURES / "tenders.json").read_bytes())
    document["paths"]["/external"]["get"]["responses"]["200"]["$ref"] = (
        "schemas/shared.yml#/Response"
    )
    calls = []

    def respond(request):
        calls.append(str(request.url))
        body = "Response:\n  description: Synthetic response\n"
        if str(request.url) == provider["spec_url"]:
            body = yaml.safe_dump(document)
        return httpx.Response(
            200, text=body, headers={"content-type": "application/yaml"}
        )

    root = tmp_path / "registry"
    _, manifest = await discover(
        candidate_path, root, fixture=True, transport=httpx.MockTransport(respond)
    )
    assert "sample_tenders_get_external" in {tool["name"] for tool in manifest}
    assert calls == [provider["spec_url"], url]
    catalog, _, _ = load(root, True)
    entry = catalog["providers"][0]["external_snapshots"][0]
    assert entry["url"] == url

    def removed(request):
        return httpx.Response(404) if str(request.url) == url else respond(request)

    with pytest.raises(ValueError, match="external snapshot"):
        await discover(
            candidate_path,
            root,
            fixture=True,
            refresh=True,
            transport=httpx.MockTransport(removed),
        )
    load(root, True)
    (root / entry["path"]).unlink()
    with pytest.raises(ValueError, match="Missing registry file"):
        load(root, True)


async def test_paid_get_remains_disabled(tmp_path, spec_transport):
    config = yaml.safe_load((FIXTURES / "candidates.yml").read_text())
    config["providers"] = config["providers"][:1]
    config["providers"][0]["paid"] = True
    candidate_path = tmp_path / "candidates.yml"
    candidate_path.write_text(yaml.safe_dump(config))
    catalog, manifest = await discover(
        candidate_path, tmp_path / "r", fixture=True, transport=spec_transport
    )
    route = next(
        o for o in catalog["providers"][0]["operations"] if o["path"] == "/status"
    )
    assert not manifest
    assert "Paid" in route["disable_reason"]


async def test_denial_pauses_other_specs_on_same_origin(tmp_path):
    config = yaml.safe_load((FIXTURES / "candidates.yml").read_text())
    for i, provider in enumerate(config["providers"]):
        provider["spec_url"] = f"https://example.com/spec{i}.json"
        provider["allowed_origins"] = ["https://example.com"]
    candidates = tmp_path / "candidates.yml"
    candidates.write_text(yaml.safe_dump(config))
    calls = []

    def deny(request):
        calls.append(str(request.url))
        return httpx.Response(429, headers={"Retry-After": "75"})

    catalog, _ = await discover(
        candidates, tmp_path / "r", fixture=True, transport=httpx.MockTransport(deny)
    )
    assert calls == ["https://example.com/spec0.json"]
    assert [p["status"] for p in catalog["providers"]] == ["restricted", "restricted"]
