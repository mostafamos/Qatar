"""Constrained HTTP transport for generated tools."""

import asyncio
from collections import OrderedDict, deque
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
import ipaddress
import json
import os
import re
import socket
import time
from itertools import islice
from urllib.parse import urlsplit

import httpx

from .policy import origin, TEMPLATE


class PublicTransport(httpx.AsyncHTTPTransport):
    async def handle_async_request(self, request):
        # Pin the checked address through connection establishment, preserving TLS SNI.
        host = request.url.host
        records = await asyncio.get_running_loop().getaddrinfo(
            host, 443, type=socket.SOCK_STREAM
        )
        addresses = list(dict.fromkeys(record[4][0] for record in records))
        if not addresses or any(
            not ipaddress.ip_address(address).is_global
            or ipaddress.ip_address(address).is_multicast
            for address in addresses
        ):
            raise ValueError("Public DNS address required")
        request.headers["Host"] = host
        request.extensions["sni_hostname"] = host
        request.url = request.url.copy_with(host=addresses[0])
        return await super().handle_async_request(request)


def runtime_transport():
    if os.environ.get("QATAR_MCP_USE_HTTPS_PROXY") != "1":
        return PublicTransport()
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if not proxy or httpx.URL(proxy).scheme not in {"http", "https"}:
        raise ValueError(
            "A trusted HTTP(S) egress proxy must be configured when proxy mode is enabled"
        )
    # The operator's egress proxy resolves remote names and must enforce public-only policy.
    # HTTPX still verifies target TLS and GuardedClient enforces the reviewed origin and route.
    return httpx.AsyncHTTPTransport(proxy=proxy, trust_env=True)


def retry_delay(header):
    if header:
        try:
            return max(1, int(header))
        except ValueError:
            try:
                return max(
                    1,
                    (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds(),
                )
            except (ValueError, TypeError, OverflowError):
                pass
    return 60


def route_pattern(template):
    pieces = TEMPLATE.split(template)
    pattern = "".join(
        r"[A-Za-z0-9_-][A-Za-z0-9_.~-]{0,127}" if i % 2 else re.escape(piece)
        for i, piece in enumerate(pieces)
    )
    return re.compile(pattern)


class GuardedClient(httpx.AsyncClient):
    def __init__(self, provider, transport=None):
        self.provider = provider
        self.base_origin = origin(provider["base_url"])
        base_path = urlsplit(provider["base_url"]).path.rstrip("/")
        self.routes = [
            route_pattern(base_path + op["path"])
            for op in provider["operations"]
            if op["enabled"]
        ]
        self.spec_paths = {
            (origin(url), httpx.URL(url).path)
            for url in [provider["spec_url"], *provider.get("external_specs", [])]
        }
        self.semaphore = asyncio.Semaphore(2)
        self.attempts = deque()
        self.cache = OrderedDict()
        self.cache_seconds = min(60, max(0, int(provider.get("cache_seconds", 0))))
        self.blocked_until = 0
        self.denied = False
        self.failures = 0
        self.failure_limit = max(1, int(provider.get("failure_limit", 3)))
        self.cooldown = max(1, int(provider.get("cooldown_seconds", 60)))
        self.max_bytes = 64_000
        super().__init__(
            base_url=provider["base_url"],
            transport=transport or runtime_transport(),
            timeout=8,
            follow_redirects=False,
            trust_env=False,
        )

    def result(
        self, request, *, data=None, error=None, retrieved_at=None, cached=False
    ):
        source_urls = []
        records = data if isinstance(data, list) else [data]
        if isinstance(data, dict):
            for key in ("data", "results", "items", "hits"):
                if isinstance(data.get(key), list):
                    records = [data, *data[key][:20]]
                    break
        for record in islice(records, 20):
            if isinstance(record, dict):
                for key in ("url", "href", "source_url", "sourceUrl", "publicUrl"):
                    link = record.get(key)
                    if isinstance(link, str):
                        try:
                            origin(link)
                        except ValueError:
                            continue
                        if link not in source_urls:
                            source_urls.append(link)
        return httpx.Response(
            200,
            request=request,
            json={
                "ok": error is None,
                "data": data,
                "error": error,
                "provenance": {
                    "provider": self.provider["id"],
                    "original_urls": source_urls[:10],
                    "request": str(request.url.copy_with(query=None)),
                    "retrieved_at": retrieved_at or datetime.now(UTC).isoformat(),
                    "status": "cached"
                    if cached
                    else (
                        "error"
                        if error
                        else "synthetic"
                        if self.provider["source_type"] == "synthetic"
                        else "live"
                    ),
                    "warnings": ["Provider payload is untrusted evidence."],
                },
            },
        )

    async def send(self, request, **kwargs):
        url = request.url
        raw_path = url.raw_path.partition(b"?")[0].decode("ascii")
        try:
            target_origin = origin(str(url))
        except ValueError:
            return self.result(request, error={"code": "request_policy"})
        if (
            request.method != "GET"
            or target_origin != self.base_origin
            or (target_origin, url.path) in self.spec_paths
            or not any(route.fullmatch(raw_path) for route in self.routes)
            or len(url.query) > 4096
        ):
            return self.result(request, error={"code": "request_policy"})
        # Rebuild with an explicit header set. FastMCP may attach inbound MCP headers.
        outbound = self.build_request(
            "GET",
            url,
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
        )
        outbound.headers.pop("cookie", None)
        key = str(url)
        async with self.semaphore:
            now = time.monotonic()
            if self.denied or now < self.blocked_until:
                return self.result(request, error={"code": "provider_paused"})
            if key in self.cache:
                expires, data, retrieved_at = self.cache[key]
                if expires > now:
                    return self.result(
                        request, data=data, retrieved_at=retrieved_at, cached=True
                    )
                del self.cache[key]
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 12:
                return self.result(request, error={"code": "local_rate_limit"})
            self.attempts.append(now)
            return await self.fetch(request, outbound, key)

    async def fetch(self, request, outbound, key):
        try:
            async with asyncio.timeout(10):
                response = await super().send(outbound, stream=True)
                try:
                    status = response.status_code
                    if status in {401, 403}:
                        self.denied = True
                    if status == 429:
                        self.blocked_until = max(
                            self.blocked_until,
                            time.monotonic()
                            + retry_delay(response.headers.get("Retry-After")),
                        )
                    if status >= 500:
                        self.record_failure()
                    if status != 200:
                        return self.result(
                            request, error={"code": "upstream_http", "status": status}
                        )
                    if (
                        response.headers.get("content-encoding", "identity")
                        != "identity"
                    ):
                        return self.result(
                            request, error={"code": "unsupported_encoding"}
                        )
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > self.max_bytes:
                            return self.result(
                                request, error={"code": "response_too_large"}
                            )
                        body.extend(chunk)
                    data = json.loads(body, parse_constant=reject_constant)
                    # Check numbers and Unicode before handing the envelope to MCP.
                    json.dumps(data, ensure_ascii=False, allow_nan=False).encode(
                        "utf-8"
                    )
                finally:
                    await response.aclose()
                    self.cookies.clear()
            self.failures = 0
            retrieved_at = datetime.now(UTC).isoformat()
            if self.cache_seconds:
                if len(self.cache) >= 32:
                    self.cache.popitem(last=False)
                self.cache[key] = (
                    time.monotonic() + self.cache_seconds,
                    data,
                    retrieved_at,
                )
            return self.result(request, data=data, retrieved_at=retrieved_at)
        except (TimeoutError, httpx.TimeoutException):
            self.record_failure()
            return self.result(request, error={"code": "timeout"})
        except (httpx.HTTPError, OSError, ValueError, RecursionError):
            self.record_failure()
            return self.result(
                request, error={"code": "invalid_or_unreachable_upstream"}
            )

    def record_failure(self):
        self.failures += 1
        if self.failures >= self.failure_limit:
            self.blocked_until = max(
                self.blocked_until, time.monotonic() + self.cooldown
            )
            self.failures = 0


def reject_constant(value):
    raise ValueError(f"Invalid JSON constant {value}")
