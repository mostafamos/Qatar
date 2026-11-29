"""Read and verify the frozen catalog without network access."""

import hashlib
import json
import os
from pathlib import Path
import tempfile

import yaml


def encode(value):
    return (
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(data)
        temporary = Path(file.name)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def local_file(root, name):
    target = (root / name).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError("Snapshot path escapes registry")
    if not target.is_file():
        raise ValueError(f"Missing registry file {name}")
    return target.read_bytes()


def load(root, fixture=False):
    root = Path(root)
    lock = json.loads(local_file(root, "registry.lock.json"))
    raw = local_file(root, "providers.yml")
    if lock.get("schema_version") != 1 or digest(raw) != lock["providers_sha256"]:
        raise ValueError("Registry version or providers.yml hash mismatch")
    catalog = yaml.safe_load(raw)
    if catalog["schema_version"] != 1 or catalog["fixture"] is not fixture:
        raise ValueError("Select the matching production or explicit fixture mode")
    specs = {}
    manifest = json.loads(local_file(root, "tools.json"))
    if digest(encode(manifest)) != lock["tools_sha256"]:
        raise ValueError("Tool manifest hash mismatch")
    names = set()
    ids = set()
    for provider in catalog["providers"]:
        provider_id = provider["id"]
        if provider_id in ids:
            raise ValueError("Duplicate provider")
        ids.add(provider_id)
        if (provider["source_type"] == "synthetic") != fixture:
            raise ValueError("Synthetic and production providers cannot mix")
        for key in ("original", "normalized"):
            if key in provider:
                entry = provider[key]
                data = local_file(root, entry["path"])
                if digest(data) != entry["sha256"]:
                    raise ValueError(f"Snapshot hash mismatch for {provider_id}")
                if key == "normalized":
                    specs[provider_id] = json.loads(data)
        for entry in provider.get("external_snapshots", []):
            if digest(local_file(root, entry["path"])) != entry["sha256"]:
                raise ValueError(f"External snapshot hash mismatch for {provider_id}")
        for op in provider["operations"]:
            name = op["tool_name"]
            if name in names:
                raise ValueError(f"Duplicate generated tool {name}")
            names.add(name)
            if op["enabled"] and provider_id not in specs:
                raise ValueError(f"Missing normalized snapshot for {provider_id}")
    expected = sorted(
        op["tool_name"]
        for p in catalog["providers"]
        for op in p["operations"]
        if op["enabled"]
    )
    if expected != sorted(t["name"] for t in manifest):
        raise ValueError("Enabled registry operations differ from manifest")
    return catalog, specs, manifest
