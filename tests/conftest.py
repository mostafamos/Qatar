from pathlib import Path

import httpx
import pytest

from qatar_mcp.discovery import discover

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def spec_requests():
    return []


@pytest.fixture
def spec_transport(spec_requests):
    def reply(request):
        spec_requests.append((request.method, str(request.url)))
        files = {
            "https://example.com/openapi.json": ("tenders.json", "application/json"),
            "https://example.org/openapi.yml": ("programs.yml", "application/yaml"),
        }
        name, content_type = files[str(request.url)]
        return httpx.Response(
            200,
            content=(FIXTURES / name).read_bytes(),
            headers={"content-type": content_type},
        )

    return httpx.MockTransport(reply)


@pytest.fixture
async def frozen(tmp_path, spec_transport):
    root = tmp_path / "registry"
    await discover(
        FIXTURES / "candidates.yml", root, fixture=True, transport=spec_transport
    )
    return root
