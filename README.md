# Qatar Opportunity MCP

An independent Python prototype for evidence-based research on Qatar business opportunities. One Streamable HTTP endpoint exposes a frozen MCP catalog and a workflow prompt. The project has no government affiliation.

The checked-in catalog includes eight Qatar sources and two third-party scraper candidates. Its only tool is `opportunity_sources`. A separate, explicitly provisioned local catalog exposes reviewed reads across Invest Qatar publications, the Qatar Open Data catalog, and Frankfurter exchange-rate references. Tender listings, funded pilots and financing feeds remain unavailable through the MCP. See the [source audit](reports/discovery.md) and [implementation report](reports/IMPLEMENTATION_SUMMARY.md).

## Install and validate

Python 3.12 is required. Development was verified on Python 3.12.14 with FastMCP 2.14.5. From the repository root on macOS or Linux:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --no-deps -r requirements.lock
python -m pip install --no-deps -e .
python -m pip check
python -m qatar_mcp.cli validate
python -m qatar_mcp.cli list-tools
pytest -q
ruff check src tests
ruff format --check src tests
```

Windows PowerShell (activation is optional):

```powershell
py -3.12 -m venv .venv
$Py = ".\.venv\Scripts\python.exe"
& $Py -m pip install --no-deps -r requirements.lock
& $Py -m pip install --no-deps -e .
& $Py -m pip check
& $Py -m qatar_mcp.cli validate
& $Py -m qatar_mcp.cli list-tools
& $Py -m pytest -q
```

## Start and connect

Try the shipped synthetic fixture registry first. It has four generated upstream-shaped tools and the diagnostic. All fixture calls use in-process mock data.

```bash
python -m qatar_mcp.cli --fixture --registry tests/fixtures/frozen validate
python -m qatar_mcp.cli --fixture --registry tests/fixtures/frozen serve --host 127.0.0.1 --port 8000
```

In PowerShell use `& $Py -m qatar_mcp.cli --fixture --registry tests/fixtures/frozen serve --host 127.0.0.1 --port 8000`. To use the checked-in diagnostic catalog, start another session with `python -m qatar_mcp.cli serve --host 127.0.0.1 --port 8000` after stopping the fixture server.

- In GitHub Copilot in VS Code, copy [examples/mcp-client.json](examples/mcp-client.json) to workspace-root `.mcp.json` and open the workspace. This uses the portable `mcpServers` format and `"type": "http"`. [VS Code MCP configuration reference](https://code.visualstudio.com/docs/agents/reference/mcp-configuration)
- For manual inspection run `npx @modelcontextprotocol/inspector`, select **Streamable HTTP**, enter `http://127.0.0.1:8000/mcp`, then connect and list tools. Inspector installation may download packages. The automated suite uses the Python MCP client without Inspector.
- Call `opportunity_sources` and use the [owner acceptance prompt](examples/opportunity-query.md). A fixture response has synthetic evidence only. The checked-in production catalog reports the gaps and provides zero upstream opportunities.

## Provision reviewed public reads locally

Discovery reads exact spec URLs from [registry/candidates.yml](registry/candidates.yml) and emits local, hashed original and filtered snapshots, `providers.yml`, `registry.lock.json`, `tools.json` and a discovery report. Source documentation review is recorded in the candidate YAML and the audit. The local registry directory is Git-ignored because redistribution rights for the snapshots were unclear.

```bash
python -m qatar_mcp.cli --registry .private-registry discover
python -m qatar_mcp.cli --registry .private-registry validate
python -m qatar_mcp.cli --registry .private-registry list-tools
python -m qatar_mcp.cli --registry .private-registry serve --host 127.0.0.1 --port 8000
```

The PowerShell equivalents use `& $Py -m` in place of `python -m`. The command without `--registry` uses the existing checked-in lock and performs zero upstream requests. After successful local provisioning, inspect the expanded catalog with `list-tools`. The reviewed catalog contains eight upstream tools and the local diagnostic. Review the freshly generated statuses if a spec fetch fails. Keep this directory private and use a network authorized to reach the providers. Runtime public egress must permit outbound HTTPS to DNS-validated public addresses. This MVP has no authenticated provider connector.

For a separately authorized owner smoke test, call `invest_qatar_searchSite` once in Inspector with `{"q":"investment incentives","limit":3}`, then open one matching publication if the result supplies a valid content slug. Expect source provenance on success or a structured error. Check the original publication for date, currency and eligibility. No applications or paid operations are available.

## Maintain a provider registry

1. Review the source's operator, terms, authentication, costs, DNS origins, data sensitivity and API documentation. Add or update its entry in `registry/candidates.yml` with an exact public spec URL, exact permitted origins, the desired documented base URL when needed, and individual reviewed read-only paths in `approved_get`. Leave unknown routes unapproved. Add exact documented schema URLs as `external_specs` if necessary and authorize their origins explicitly.
2. Stage changes with `python -m qatar_mcp.cli --registry .private-registry-review discover`, or deliberately refresh an existing local registry with `python -m qatar_mcp.cli --registry .private-registry discover --refresh`. To compare the current and staged flavors, use `git diff --no-index .private-registry/providers.yml .private-registry-review/providers.yml` and compare `tools.json` the same way. A failed fetch of a previously verified spec or required snapshot leaves the previous registry available. Switch the registry directory at the next server start after review.
3. Run `validate` and inspect `list-tools`. Only publish snapshots whose redistribution is authorized. Restart from that reviewed directory. Adding a supported GET route requires YAML and snapshots alone.

A discovery run makes one GET per distinct configured URL, with a byte limit and timeouts. It follows no redirects and performs no retries. Unsupported versions, circular or unapproved references, non-scalar request parameters, non-GET routes, unknown credentials, paid routes and unapproved origins are excluded. A provider may declare additional servers, but execution uses a single reviewed base. The tool input policy enforces provider schemas and conservative input limits.

## Deploy locally with Docker

```bash
docker build -t qatar-opportunity-mcp .
docker run --rm -p 127.0.0.1:8000:8000 qatar-opportunity-mcp
```

The non-root container binds internally to all interfaces. Keep the host port loopback-only in local runs. In a managed deployment use TLS, an authenticated ingress with tenant isolation and request limits, and restrictive network policies. The server has no application-layer client authentication. If mounting a private registry into Docker, give UID 10001 read access via an explicit mount or ACL and pass `--registry /app/private serve --host 0.0.0.0 --port 8000`. No cloud deployment is included.

## How calls work

Startup checks local hashes, imports filtered specs with FastMCP, mounts one namespace per provider and checks the active catalog against the locked manifest. Listing tools is local. On a call, the gateway validates arguments, builds a GET to the specific configured HTTPS origin and checks the route before dispatch. It discards inbound headers and cookies, uses TLS and DNS address pinning, blocks redirects and private addresses, and enforces provider limits. Errors and provenance are returned as structured data. Provider text and link fields are evidence to verify. Use the original source when deciding eligibility.

Each provider has at most two in-flight requests and 12 upstream attempts per minute per process. One call returns at most one page within a 64 KB upstream body budget. Explicit page size is capped at 25 and page/offset at 1,000. A 401 or 403 pauses that provider until restart. A 429 observes `Retry-After` with a 60-second fallback. Repeated network and server errors trip a configurable circuit breaker (`failure_limit`, `cooldown_seconds` in candidate YAML). Caching is off by default. Enable it with `cache_seconds` (up to 60 seconds) only if the source permits it. Cache entries retain the original retrieval timestamp.

The prototype's permitted public reads can provide investment and program publication evidence. The client must report missing fields and missing coverage. There is no unified search over procurement and grant feeds in this release.

### Cross-source insight prompt

Use [the prompt template](examples/cross-source-insight.md) or request the MCP prompt `opportunity_workflow` with your objective. It includes every enabled provider and tool in the loaded registry. Discovery also regenerates `opportunity-prompt.md` inside the selected registry directory.

Managed environments that require an outbound proxy can opt in with `QATAR_MCP_USE_HTTPS_PROXY=1` and an operator-configured `HTTPS_PROXY`. The trusted proxy must enforce public destination policy. TLS verification and application-level origin and route checks still apply. Direct DNS pinning remains the default.

## Bounded opportunity search

Call `opportunity_search` with a sector or short query and optional `extra_terms`. It expands reviewed English and Arabic vocabulary, searches the enabled publication and dataset catalog routes, and returns a trace, potential leads, and separate market metadata. The default run uses at most 12 query variants, one page per query, 30 upstream calls and 60 seconds. A provider denial or rate limit stops further calls to that provider. A publication search hit needs official detail and status verification. See [opportunity quality](reports/opportunity_quality.md) for coverage and remaining limitations.
