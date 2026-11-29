import pytest

from qatar_mcp.opportunity_workflow import search
from qatar_mcp.query_planner import plan


def test_bilingual_bounded_plan():
    result = plan("gaming", ["gaming", "game studio"])
    assert result["variants"][0] == "gaming"
    assert "game development" in result["variants"]
    assert "تطوير الألعاب" in result["variants"]
    assert len(result["variants"]) <= 12
    assert len({x.casefold() for x in result["variants"]}) == len(result["variants"])
    assert "toys" in result["adjacent"]


async def test_fallback_dedup_and_trace():
    calls = []

    async def invoke(name, args):
        calls.append((name, args))
        if name == "invest_qatar_searchSite" and args["q"] == "video games":
            return {
                "ok": True,
                "data": {
                    "data": [
                        {
                            "title": "Video games startup program",
                            "url": "https://example.com/a",
                        },
                        {
                            "title": "Video games startup program",
                            "url": "https://example.com/a",
                        },
                    ]
                },
            }
        if name == "qatar_open_data_getDatasets":
            return {
                "ok": True,
                "data": {
                    "results": [
                        {
                            "dataset_id": "toys",
                            "metas": {
                                "default": {"title": "Toys and sports equipment"}
                            },
                        }
                    ]
                },
            }
        return {"ok": True, "data": {"data": []}}

    result = await search(
        "gaming", invoke, {"invest_qatar_searchSite", "qatar_open_data_getDatasets"}
    )
    assert any(a.get("q") == "video games" for _, a in calls)
    assert len(result["potential_leads"]) == 1
    assert len(result["market_evidence"]) == 1
    assert result["market_evidence"][0]["relevance"] == "adjacent"
    assert result["actionable_opportunities"] == []
    assert result["stopping_reason"] == "relevant_lead_found"


async def test_denial_and_budget():
    calls = []

    async def denied(name, args):
        calls.append(name)
        return {"ok": False, "error": {"status": 429, "code": "upstream_http"}}

    result = await search("gaming", denied, {"invest_qatar_searchSite"})
    assert calls == ["invest_qatar_searchSite"]
    assert result["skipped_sources"]

    async def empty(name, args):
        return {"ok": True, "data": {"data": []}}

    result = await search("gaming", empty, {"invest_qatar_searchSite"}, max_calls=2)
    assert result["calls"] == 2
    assert result["stopping_reason"] == "budget_exhausted"


@pytest.mark.parametrize("value", [0, 31])
async def test_invalid_budget(value):
    with pytest.raises(ValueError):
        await search("gaming", None, set(), max_calls=value)
