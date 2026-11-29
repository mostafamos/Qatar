# Implementation report

## Delivery

Destination is the private GitHub repository `mostafamos/qatar-opportunity-mcp`. The implementation is committed locally on `main`. GitHub's authenticated account resolved to `mostafamos`, the repository lookup returned HTTP 404, and the integration rejected `createRepository` with “Resource not accessible by integration.” Remote publication and GitHub Actions execution are pending repository creation and connector write access.

## Source results

The [discovery audit](discovery.md) records one row per provider and one row per third-party candidate with the source links, observed HTTP results, authentication, costs, supported scope and blockers. Four OpenAPI documents were retrieved. Two official or official-publisher sources and one third-party build matched the expected identity. The remaining Apify build exposed a different actor slug. There were 32 observed operations, including three from the mismatched document. Two Invest Qatar GET operations were approved for local provisioning.

| Catalog | Real upstream providers enabled | Upstream tools enabled | Local tools |
|---|---:|---:|---:|
| Checked-in release | 0 | 0 | 1 |
| Locally provisioned release | 1 | 2 | 1 |
| Explicit fixture registry | 0 | 4 synthetic | 1 |

No business endpoints or scraper jobs were called during the implementation. The local production manifest was validated without network requests. Fixture calls validate adapter behavior, request handling and protocol registration. Provider data retrieval, coverage and eligibility conclusions remain unverified.

## Commercial viability

| Capability | Available evidence | Current coverage |
|---|---|---|
| Government contracts | Monaqasat and Ashghal provide browser-based tender information. | No authorized automated tender source. |
| Funded AI or innovation pilots | QRDI publishes program and challenge information. | No structured challenge or pilot feed in the MCP. |
| SME and startup financing | QDB, Startup Qatar and QSTP publish program information. | No authorized structured financing or grants feed. |
| Investment incentives | Invest Qatar documents are searchable through RELAYTO after local provisioning. | Publication evidence only. Eligibility, completeness and deadlines need source review. |

The prototype does not meet the commercial coverage gate. The next integration should be a documented, authorized read-only tender feed from MoF or Ashghal, followed by a QRDI challenge feed and a QDB or Startup Qatar program feed.

## Design and verification

- Python 3.12.14 and FastMCP 2.14.5 were used. FastMCP imports one filtered specification per enabled provider and mounts it with a provider prefix. Streamable HTTP serves `/mcp`, the diagnostic and the workflow prompt.
- Registry loading checks catalog, manifest and snapshot hashes. Discovery has an explicit refresh path, writes a reviewed policy catalog and preserves the prior registry when a verified spec or dependency becomes unavailable. Requests during tool listing use the local registry exclusively. See the [setup and refresh commands](../README.md).
- Upstream dispatch permits exact approved HTTPS GET routes, checks inputs, validates and pins a public DNS address, strips inbound headers, blocks redirects and applies rate, cache, circuit breaker and response-size policy. The prototype supports documented anonymous reads. Credentialed connectors, paid jobs, Swagger 2 conversion and complex request parameter serialization are outside the implemented scope.
- `pytest -q` passed 28 tests with zero failures and zero skips. FastMCP's Authlib integration emitted two upstream deprecation warnings. `ruff check src tests`, `ruff format --check src tests`, and `python -m pip check` passed. A local stateful Streamable HTTP session initialized, listed five fixture tools and made a synthetic tool call. Production, private and fixture registries passed offline validation.
- Docker uses a digest-pinned Python base, pinned Python packages and a non-root UID. The managed build uses its trusted CA through an optional BuildKit secret. The container's registry validation runs with networking disabled. GitHub Actions is configured for offline mock tests, lint, formatting and catalog validation.
- The checked-in registry ships audit metadata and hashes for real specs. Raw and normalized provider documents stay local because redistribution rights were unclear. Fixture snapshots in Git are original synthetic data. The prototype makes no cloud deployment and has no built-in ingress authentication.

Start the fixture server with `python -m qatar_mcp.cli --fixture --registry tests/fixtures/frozen serve`, connect a client at `http://127.0.0.1:8000/mcp`, inspect the catalog and run the [owner acceptance prompt](../examples/opportunity-query.md). Expect synthetic records only. To try real publication evidence, provision the private registry first and make a separately authorized read-only smoke call as described in the [README](../README.md).
