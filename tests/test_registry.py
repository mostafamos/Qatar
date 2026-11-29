from pathlib import Path

import pytest

from qatar_mcp.registry import load


def test_audit_and_frozen_production():
    catalog, specs, manifest = load("registry")
    assert {
        p["id"] for p in catalog["providers"] if p["source_type"] != "third_party"
    } == {
        "qatar_open_data",
        "invest_qatar",
        "monaqasat",
        "ashghal",
        "qdb",
        "qoi",
        "startup_qatar",
        "qstp",
    }
    verified = [p for p in catalog["providers"] if p["status"] == "verified_spec"]
    assert sum(len(p["operations"]) for p in verified) == 29
    assert len(verified) == 3
    assert (
        len([p for p in catalog["providers"] if p["source_type"] == "third_party"]) == 2
    )
    assert sum(len(p["operations"]) for p in catalog["providers"]) == 32
    assert (
        sum(o["approved"] for p in catalog["providers"] for o in p["operations"]) == 2
    )
    assert all(not o["enabled"] for p in catalog["providers"] for o in p["operations"])
    assert not specs and not manifest
    report = Path("reports/discovery.md").read_text()
    assert all(p["display_name"] in report for p in catalog["providers"])


async def test_fail_closed(frozen):
    with pytest.raises(ValueError, match="fixture mode"):
        load(frozen)
    catalog, _, _ = load(frozen, True)
    normalized = catalog["providers"][0]["normalized"]
    file = frozen / normalized["path"]
    original = file.read_bytes()
    file.write_bytes(original + b" ")
    with pytest.raises(ValueError, match="hash mismatch"):
        load(frozen, True)
    file.unlink()
    with pytest.raises(ValueError, match="Missing registry file"):
        load(frozen, True)


async def test_operation_metadata(frozen):
    catalog, _, manifest = load(frozen, True)
    operations = {o["path"]: o for o in catalog["providers"][0]["operations"]}
    md = operations["/tenders/{id}"]
    assert md["parameters"][0]["schema"]["minLength"] == 1
    assert md["parameters"][1]["schema"]["enum"] == ["ar", "en"]
    assert md["tool_name"] != operations["/tenders"]["tool_name"]
    assert md["operation_id"] == operations["/tenders"]["operation_id"] == "lookup"
    assert operations["/status"]["operation_id"] == "get_status"
    assert "External reference" in operations["/external"]["disable_reason"]
    assert "authentication" in operations["/secret"]["disable_reason"]
    assert not operations["/write"]["enabled"]
    assert len(manifest) == 4


async def test_freeze_write_failure_restores_previous_registry(frozen, monkeypatch):
    from qatar_mcp import discovery

    catalog, _, manifest = load(frozen, True)
    before = (frozen / "providers.yml").read_bytes()
    replacement = dict(catalog, audited_at="synthetic future timestamp")
    write = discovery.write_atomic

    def fail_manifest(path, data):
        if path.name == "tools.json":
            raise OSError("synthetic write error")
        write(path, data)

    monkeypatch.setattr(discovery, "write_atomic", fail_manifest)
    with pytest.raises(OSError, match="synthetic write error"):
        discovery.freeze(frozen, replacement, manifest)
    assert (frozen / "providers.yml").read_bytes() == before
    load(frozen, True)
