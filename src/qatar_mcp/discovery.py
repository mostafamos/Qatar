"""Explicit bounded discovery; no business endpoints are called."""

import asyncio
from datetime import UTC, datetime
import os
from pathlib import Path
import re
from urllib.parse import unquote, urldefrag, urljoin, urlsplit

import httpx
import yaml

from .policy import METHODS, origin, rejection, safe_path
from .registry import digest, encode, load, write_atomic
from .server import generated_manifest, opportunity_prompt

MAX_SPEC = 3_000_000
MIME = {
    "application/json",
    "application/yaml",
    "application/x-yaml",
    "text/yaml",
    "text/x-yaml",
    "application/openapi+json",
    "application/openapi+yaml",
    "application/vnd.oai.openapi+json",
    "application/vnd.oai.openapi+yaml",
}


class Unsupported(ValueError):
    pass


class FetchFailure(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def parse_mapping(raw):
    events = yaml.parse(raw, Loader=yaml.SafeLoader)
    for event in events:
        if isinstance(event, yaml.AliasEvent):
            raise Unsupported("YAML aliases are unsupported")
    doc = yaml.safe_load(raw)
    if not isinstance(doc, dict):
        raise ValueError("Expected an OpenAPI mapping")
    return doc


def parse(raw):
    doc = parse_mapping(raw)
    if not re.fullmatch(r"3\.[01]\.\d+", str(doc.get("openapi", ""))):
        raise Unsupported("Only OpenAPI 3.0 and 3.1 are supported")
    if not isinstance(doc.get("paths"), dict) or not isinstance(doc.get("info"), dict):
        raise ValueError("Spec must include paths and info mappings")
    return doc


class References:
    def __init__(self, root_url, root, external):
        self.root_url = root_url
        self.documents = {root_url: root, **external}

    def resolve(self, value):
        return self.expand(value, self.root_url, (), 0, [30_000])

    def expand(self, value, base, chain, depth, budget):
        budget[0] -= 1
        if depth > 60 or budget[0] < 0:
            raise Unsupported("Schema expansion exceeded its limit")
        if isinstance(value, list):
            return [self.expand(v, base, chain, depth + 1, budget) for v in value]
        if not isinstance(value, dict):
            return value
        if "$ref" in value:
            ref = value["$ref"]
            if not isinstance(ref, str):
                raise Unsupported("Schema reference must be a string")
            document, fragment = urldefrag(urljoin(base, ref))
            address = (document, fragment)
            if document not in self.documents:
                raise Unsupported(
                    "External reference requires a separately approved snapshot"
                )
            if address in chain:
                raise Unsupported("Recursive schema is unsupported")
            if any(key not in {"$ref", "summary", "description"} for key in value):
                raise Unsupported("Reference siblings cannot be safely flattened")
            target = self.documents[document]
            pointer = unquote(fragment)
            if pointer and not pointer.startswith("/"):
                raise Unsupported("Only JSON pointer fragments are supported")
            if pointer:
                for part in pointer[1:].split("/"):
                    part = part.replace("~1", "/").replace("~0", "~")
                    target = (
                        target[int(part)] if isinstance(target, list) else target[part]
                    )
            return self.expand(target, document, (*chain, address), depth + 1, budget)
        if any(key in value for key in ("$dynamicRef", "$recursiveRef", "$id")):
            raise Unsupported("Dynamic or rebased references are unsupported")
        return {
            str(k): self.expand(v, base, chain, depth + 1, budget)
            for k, v in value.items()
        }


def base_urls(servers, provider):
    urls = []
    for server in servers:
        if server.get("variables") or "{" in server["url"]:
            raise Unsupported("Server variables are unsupported")
        url = urljoin(provider["spec_url"], server["url"]).rstrip("/")
        parts = urlsplit(url)
        if (
            origin(url) not in provider["allowed_origins"]
            or parts.query
            or not safe_path(parts.path or "/")
        ):
            raise Unsupported(
                "Server URL is outside the approved origins or path policy"
            )
        urls.append(url)
    return urls


def tool_id(raw, method, path, used):
    slug = re.sub(r"[^A-Za-z0-9]+", "_", raw or f"{method}_{path}").strip("_")[:38]
    slug = slug or "operation"
    name = slug
    if name in used:
        name = f"{slug[:25]}_{digest(f'{method} {path}'.encode())[:12]}"
    if name in used:
        raise ValueError("Generated operation ID collision")
    used.add(name)
    return name


def input_schema(parameters):
    props = {p["name"]: p["schema"] for p in parameters}
    return {
        "type": "object",
        "properties": props,
        "additionalProperties": False,
        "required": [p["name"] for p in parameters if p.get("required")],
    }


def importer_route(provider, op, local_id):
    parameters = []
    for parameter in op["parameters"]:
        p = {**parameter, "schema": dict(parameter["schema"])}
        if p["in"] == "path" and p["schema"].get("type") == "string":
            p["schema"]["maxLength"] = min(128, p["schema"].get("maxLength", 128))
        if p["name"] in {"limit", "page_size", "per_page"}:
            p["schema"]["maximum"] = min(25, p["schema"].get("maximum", 25))
            default = p["schema"].get("default")
            if isinstance(default, int):
                p["schema"]["default"] = min(25, default)
        parameters.append(p)
    op["parameters"] = parameters
    op["input_schema"] = input_schema(parameters)
    return {
        "operationId": local_id,
        "description": f"{provider['display_name']} | {provider['category']} | "
        f"Read {op['method']} {op['path']} for source evidence.",
        "parameters": parameters,
        "responses": {
            "200": {
                "description": "Data or structured upstream error with provenance",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "required": ["ok", "data", "error", "provenance"],
                            "properties": {
                                "ok": {"type": "boolean"},
                                "data": {},
                                "error": {},
                                "provenance": {"type": "object"},
                            },
                        }
                    }
                },
            }
        },
    }


def normalize(doc, provider, external):
    refs = References(provider["spec_url"], doc, external)
    defaults = base_urls(doc.get("servers") or [{"url": "/"}], provider)
    selected = provider.get("selected_base", defaults[0])
    if selected not in defaults:
        raise Unsupported("Selected base URL is absent from the document")
    provider["base_url"] = selected
    normalized = {
        "openapi": "3.1.0",
        "info": {"title": provider["display_name"], "version": "1"},
        "servers": [{"url": selected}],
        "paths": {},
    }
    used = set()
    operations = []
    for path, item in sorted(doc["paths"].items()):
        if not path.startswith("/") or not isinstance(item, dict):
            raise ValueError("Invalid OpenAPI path item")
        if "$ref" in item:
            try:
                item = refs.resolve(item)
            except (Unsupported, KeyError, TypeError, IndexError):
                provider.setdefault("path_blockers", []).append(path)
                continue
        for method, raw in sorted(item.items()):
            if method not in METHODS:
                continue
            if not isinstance(raw, dict):
                raise ValueError("Invalid operation object")
            op_id = raw.get("operationId")
            local_id = tool_id(op_id, method, path, used)
            op = {
                "operation_id": op_id or local_id,
                "tool_name": f"{provider['id']}_{local_id}",
                "method": method.upper(),
                "path": path,
                "source_spec_pointer": f"/paths/{path.replace('~', '~0').replace('/', '~1')}/{method}",
                "summary": raw.get("summary", ""),
                "description": raw.get("description", ""),
                "category": provider["category"],
                "security": raw.get("security", doc.get("security", [])),
                "parameters": [],
                "request_body": None,
                "responses": {},
                "server_urls": defaults,
                "enabled": False,
                "approved": False,
                "execution_status": "not_live_tested",
            }
            operations.append(op)
            try:
                params = {}
                for param in item.get("parameters", []) + raw.get("parameters", []):
                    p = refs.resolve(param)
                    params[(p["in"], p["name"])] = p
                op["parameters"] = list(params.values())
                op["request_body"] = refs.resolve(raw.get("requestBody"))
                op["responses"] = refs.resolve(raw["responses"])
                servers = raw.get("servers", item.get("servers"))
                if servers:
                    op["server_urls"] = base_urls(servers, provider)
                    if selected not in op["server_urls"]:
                        raise Unsupported("Operation uses a different base URL")
                reason = rejection(provider, method, path, op)
                if reason:
                    raise Unsupported(reason)
                converted = importer_route(provider, op, local_id)
                normalized["paths"].setdefault(path, {})[method] = converted
                op["approved"] = op["enabled"] = True
            except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
                op["disable_reason"] = (
                    str(exc)
                    if isinstance(exc, Unsupported)
                    else "Invalid schema metadata"
                )
    return operations, normalized


async def fetch_spec(client, url):
    # Candidate URLs are exact documented URLs. Redirects require a local policy edit.
    async with (
        asyncio.timeout(18),
        client.stream("GET", url, follow_redirects=False) as response,
    ):
        status = response.status_code
        if status != 200:
            raise FetchFailure(status, f"Specification HTTP {status}; no retry")
        content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
        plain_yaml = content_type == "text/plain" and urlsplit(url).path.endswith(
            (".yaml", ".yml")
        )
        if content_type not in MIME and not plain_yaml:
            raise FetchFailure(status, "Unsupported spec content type")
        if response.headers.get("content-encoding", "identity") != "identity":
            raise FetchFailure(status, "Compressed specification is unsupported")
        data = bytearray()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > MAX_SPEC:
                raise FetchFailure(status, "Specification exceeds byte limit")
            data.extend(chunk)
        return bytes(data)


async def cached_spec(client, provider, url, requested, paused):
    host = origin(url)
    if host not in provider["allowed_origins"]:
        raise Unsupported("Spec origin is not approved for this provider")
    if url not in requested:
        if host in paused:
            raise FetchFailure(paused[host], "Origin paused after denial or rate limit")
        try:
            requested[url] = await fetch_spec(client, url)
        except (httpx.HTTPError, TimeoutError, ValueError) as exc:
            requested[url] = exc
            if isinstance(exc, FetchFailure) and exc.status in {401, 403, 429}:
                paused[host] = exc.status
    result = requested[url]
    if isinstance(result, Exception):
        raise result
    return result


def snapshot(snapshots, pid, label, data, ext):
    sha = digest(data)
    path = f"specs/{pid}-{label}-{sha}.{ext}"
    snapshots.append((path, data))
    return {"path": path, "sha256": sha}


async def external_documents(client, provider, requested, paused, snapshots):
    urls = provider.get("external_specs", [])
    if len(urls) > 8 or len(set(urls)) != len(urls):
        raise ValueError(
            "External specs must list at most eight unique documented URLs"
        )
    documents = {}
    files = []
    blocked = []
    for url in urls:
        try:
            data = await cached_spec(client, provider, url, requested, paused)
            documents[url] = parse_mapping(data)
            files.append(
                {
                    "url": url,
                    **snapshot(snapshots, provider["id"], "external", data, "schema"),
                }
            )
        except (
            httpx.HTTPError,
            TimeoutError,
            ValueError,
            yaml.YAMLError,
            RecursionError,
        ) as exc:
            blocked.append({"url": url, "outcome": type(exc).__name__})
    if files:
        provider["external_snapshots"] = files
    if blocked:
        provider["external_blockers"] = blocked
    return documents


def report(catalog):
    header = (
        "# Source audit\n\n"
        f"Audit timestamp (UTC) {catalog['audited_at']}. "
        "Discovery used documentation and specifications only. "
        "Business endpoint execution remains untested.\n\n"
    )
    lines = [
        header,
        "| Provider | Source/status | Spec and HTTP | Access and scope | Discovered / approved / enabled |",
        "|---|---|---|---|---|",
    ]
    for p in catalog["providers"]:
        ops = p["operations"]
        counts = f"{len(ops)} / {sum(o['approved'] for o in ops)} / {sum(o['enabled'] for o in ops)}"
        spec = f"[spec]({p['spec_url']})" if p.get("spec_url") else "—"
        http = f"{p.get('openapi', '—')}, {p.get('spec_http', '—')}"
        lines.append(
            f"| [{p['display_name']}]({p['source_home']}) | {p['source_type']}, "
            f"{p['status']} | {spec}, {http} | {p.get('audit', '—')} | {counts} |"
        )
    return "\n".join(lines) + "\n"


def freeze(root, catalog, manifest, snapshots=(), *, expected_lock=None):
    raw = yaml.safe_dump(catalog, sort_keys=False, allow_unicode=True).encode()
    tools = encode(manifest)
    lock = {
        "schema_version": 1,
        "providers_sha256": digest(raw),
        "tools_sha256": digest(tools),
    }
    updates = {
        "providers.yml": raw,
        "tools.json": tools,
        "discovery.md": report(catalog).encode(),
        "opportunity-prompt.md": (opportunity_prompt(catalog) + "\n").encode(),
        "registry.lock.json": encode(lock),
    }
    root.mkdir(parents=True, exist_ok=True)
    writing = root / ".registry-write"
    try:
        fd = os.open(writing, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise ValueError("Another registry update is in progress") from exc
    try:
        old = {
            name: (root / name).read_bytes() if (root / name).exists() else None
            for name in updates
        }
        if (
            expected_lock is not None
            and digest(old["registry.lock.json"] or b"") != expected_lock
        ):
            raise ValueError("Registry changed during discovery; review and retry")
        for path, data in snapshots:
            write_atomic(root / path, data)
        replaced = []
        try:
            for name, data in updates.items():
                write_atomic(root / name, data)
                replaced.append(name)
        except OSError:
            for name in reversed(replaced):
                if old[name] is None:
                    (root / name).unlink()
                else:
                    write_atomic(root / name, old[name])
            raise
    finally:
        os.close(fd)
        writing.unlink()


async def discover(candidates, root, *, refresh=False, fixture=False, transport=None):
    root = Path(root)
    old = None
    previous_lock = root / "registry.lock.json"
    baseline = previous_lock.read_bytes() if previous_lock.exists() else b""
    if baseline:
        old, _, previous_manifest = load(root, fixture)
        if not refresh:
            return old, previous_manifest
    config = yaml.safe_load(Path(candidates).read_text(encoding="utf-8"))
    if config["fixture"] is not fixture:
        raise ValueError("Candidate list does not match selected fixture mode")
    if fixture and transport is None:
        raise ValueError(
            "Fixture discovery requires an injected mock transport. Use the shipped frozen fixtures."
        )
    ids = [entry["id"] for entry in config["providers"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate provider in candidates")
    catalog = {
        "schema_version": 1,
        "fixture": fixture,
        "audited_at": datetime.now(UTC).isoformat(),
        "providers": [],
    }
    specs, snapshots, fetched, paused, failed = {}, [], {}, {}, []
    async with httpx.AsyncClient(
        timeout=8,
        transport=transport,
        headers={"Accept-Encoding": "identity"},
    ) as client:
        for entry in config["providers"]:
            provider = {**entry, "operations": []}
            catalog["providers"].append(provider)
            pid = entry["id"]
            if not re.fullmatch(r"[a-z][a-z_0-9]{0,19}", pid):
                raise ValueError("Provider ID must be a short lowercase slug")
            url = entry.get("spec_url")
            if not url:
                continue
            try:
                raw = await cached_spec(client, provider, url, fetched, paused)
                provider["spec_http"] = 200
                doc = parse(raw)
                provider["openapi"] = doc["openapi"]
                external = await external_documents(
                    client, provider, fetched, paused, snapshots
                )
                provider["operations"], normalized = normalize(doc, provider, external)
                prefix = provider.get("expected_path_prefix")
                if prefix and any(
                    not op["path"].startswith(prefix) for op in provider["operations"]
                ):
                    if normalized["paths"]:
                        raise Unsupported(
                            "Approved routes differ from the documented source identity"
                        )
                    provider["status"] = "unverified"
                    provider["discovery_error"] = (
                        "Spec routes do not match the documented actor identity"
                    )
                else:
                    provider["status"] = "verified_spec"
                specs[pid] = normalized
                for key, data, ext in (
                    ("original", raw, "openapi"),
                    ("normalized", encode(normalized), "json"),
                ):
                    provider[key] = snapshot(snapshots, pid, key, data, ext)
            except (
                httpx.HTTPError,
                TimeoutError,
                ValueError,
                KeyError,
                TypeError,
                yaml.YAMLError,
                RecursionError,
            ) as exc:
                status = getattr(exc, "status", None)
                if status:
                    provider["spec_http"] = status
                provider["status"] = (
                    "restricted"
                    if status in (401, 403, 429)
                    else "not_found"
                    if status == 404
                    else "unsupported"
                    if isinstance(exc, Unsupported)
                    else "error"
                )
                reason = (
                    str(exc)
                    if isinstance(exc, (Unsupported, FetchFailure))
                    else type(exc).__name__
                )
                provider["discovery_error"] = reason
                failed.append(f"{pid}: {reason}")
    previous_verified = {
        p["id"]
        for p in (old or {}).get("providers", [])
        if p["status"] == "verified_spec" and "original" in p
    }
    current_verified = {
        p["id"] for p in catalog["providers"] if p["status"] == "verified_spec"
    }

    def external_keys(entries):
        return {
            (p["id"], x["url"])
            for p in entries
            for x in p.get("external_snapshots", [])
        }

    if external_keys((old or {}).get("providers", [])) - external_keys(
        catalog["providers"]
    ):
        raise ValueError(
            "Refresh kept previous registry because an external snapshot was unavailable"
        )
    if previous_verified - current_verified:
        raise ValueError(
            "Refresh kept previous registry. "
            + "; ".join(
                failed
                or [
                    f"Verified provider removed: {provider}"
                    for provider in sorted(previous_verified - current_verified)
                ]
            )
        )
    manifest = await generated_manifest(catalog, specs)
    expected = {
        op["tool_name"]: op
        for p in catalog["providers"]
        for op in p["operations"]
        if op["enabled"]
    }
    if {tool["name"] for tool in manifest} != set(expected):
        raise ValueError("FastMCP produced an unexpected catalog")
    for tool in manifest:
        schema = tool["inputSchema"]
        approved = expected[tool["name"]]["input_schema"]
        if set(schema.get("properties", {})) != set(approved["properties"]) or set(
            schema.get("required", [])
        ) != set(approved["required"]):
            raise ValueError(f"FastMCP input mismatch for {tool['name']}")
    freeze(root, catalog, manifest, snapshots, expected_lock=digest(baseline))
    return catalog, manifest
