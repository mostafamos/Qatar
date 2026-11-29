"""Operator commands for discovery and Streamable HTTP serving."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

from .discovery import discover
from .registry import load
from .server import build, generated_manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=Path("registry"))
    parser.add_argument("--fixture", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("discover")
    fetch.add_argument(
        "--candidates", type=Path, default=Path("registry/candidates.yml")
    )
    fetch.add_argument("--refresh", action="store_true")
    commands.add_parser("validate")
    commands.add_parser("list-tools")
    serve = commands.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        if args.command == "discover":
            catalog, manifest = asyncio.run(
                discover(
                    args.candidates,
                    args.registry,
                    refresh=args.refresh,
                    fixture=args.fixture,
                )
            )
            print(
                f"Frozen catalog: {len(catalog['providers'])} sources, {len(manifest)} upstream tools"
            )
            for provider in catalog["providers"]:
                print(
                    provider["id"],
                    provider["status"],
                    provider.get("discovery_error", ""),
                )
        elif args.command in {"validate", "list-tools"}:
            catalog, specs, manifest = load(args.registry, args.fixture)
            if asyncio.run(generated_manifest(catalog, specs)) != manifest:
                raise ValueError("Tool manifest differs from FastMCP registration")
            if args.command == "validate":
                print(f"Valid frozen registry with {len(manifest)} upstream tools")
            else:
                tools = asyncio.run(
                    generated_manifest(catalog, specs, include_local=True)
                )
                print(json.dumps(tools, indent=2))
        else:
            build(args.registry, args.fixture).run(
                transport="streamable-http",
                host=args.host,
                port=args.port,
                path="/mcp",
            )
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(f"Registry or server error: {exc}")


if __name__ == "__main__":
    main()
