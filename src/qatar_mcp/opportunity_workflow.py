"""Run bounded searches using only approved, already registered MCP tools."""

import asyncio
from datetime import UTC, datetime
import re
import time
from urllib.parse import urlsplit

from .query_planner import plan


def _terms_match(record, terms):
    content = " ".join(
        str(record.get(k, "")) for k in ("title", "summary", "description")
    ).casefold()
    return any(
        re.search(r"(?<!\w)" + re.escape(t.casefold()) + r"(?!\w)", content)
        for t in terms
        if len(t) >= 2
    )


def _safe_url(value):
    if not isinstance(value, str):
        return None
    parsed = urlsplit(value)
    return (
        value
        if parsed.scheme == "https" and parsed.hostname and not parsed.username
        else None
    )


async def search(
    query, invoke, enabled, extra_terms=None, max_queries=12, max_calls=30, seconds=60
):
    if not 1 <= max_calls <= 30 or not 1 <= seconds <= 60:
        raise ValueError("Limits exceed configured maximum")
    planning = plan(query, extra_terms, max_queries)
    start = time.monotonic()
    trace, evidence, seen, blocked = [], [], set(), set()
    calls = 0
    stop = "complete"
    for index, term in enumerate(planning["variants"]):
        for provider, name in (
            ("invest_qatar", "invest_qatar_searchSite"),
            ("qatar_open_data", "qatar_open_data_getDatasets"),
        ):
            if name not in enabled or provider in blocked:
                continue
            if calls >= max_calls or time.monotonic() - start >= seconds:
                stop = "budget_exhausted"
                break
            args = (
                {"q": term, "limit": 5}
                if provider == "invest_qatar"
                else {"where": "search('" + term.replace("'", "''") + "')", "limit": 5}
            )
            remaining = seconds - (time.monotonic() - start)
            calls += 1
            try:
                envelope = await asyncio.wait_for(
                    invoke(name, args), timeout=max(0.001, remaining)
                )
            except asyncio.TimeoutError:
                stop = "budget_exhausted"
                trace.append(
                    {
                        "provider": provider,
                        "operation": name,
                        "query": term,
                        "page": 1,
                        "outcome": stop,
                    }
                )
                break
            except Exception:
                envelope = {"ok": False, "error": {"code": "unavailable"}}
            if not isinstance(envelope, dict) or envelope.get("ok") is not True:
                error = envelope.get("error") if isinstance(envelope, dict) else {}
                error = error if isinstance(error, dict) else {}
                code, status = error.get("code"), error.get("status")
                outcome = (
                    "not_authorized" if status in (401, 403) else "source_unavailable"
                )
                if status in (401, 403, 429) or code in (
                    "provider_paused",
                    "local_rate_limit",
                ):
                    blocked.add(provider)
                trace.append(
                    {
                        "provider": provider,
                        "operation": name,
                        "query": term,
                        "page": 1,
                        "outcome": outcome,
                        "error": code,
                        "http_status": status,
                    }
                )
                continue
            payload = envelope.get("data")
            rows = (
                payload.get("data" if provider == "invest_qatar" else "results")
                if isinstance(payload, dict)
                else None
            )
            if not isinstance(rows, list):
                trace.append(
                    {
                        "provider": provider,
                        "operation": name,
                        "query": term,
                        "page": 1,
                        "outcome": "malformed_response",
                    }
                )
                continue
            accepted = 0
            for row in rows[:5]:
                if not isinstance(row, dict):
                    continue
                meta = (
                    row.get("metas", {}).get("default", {})
                    if isinstance(row.get("metas"), dict)
                    else {}
                )
                record = {
                    "title": row.get("title") or meta.get("title"),
                    "summary": row.get("summary") or meta.get("description"),
                }
                relevant = _terms_match(record, planning["variants"])
                adjacent = _terms_match(record, planning["adjacent"])
                if not relevant and not adjacent:
                    continue
                url = _safe_url(row.get("url"))
                key = (
                    provider,
                    url or row.get("dataset_id") or str(record["title"]).casefold(),
                )
                if key in seen:
                    continue
                seen.add(key)
                accepted += 1
                evidence.append(
                    {
                        "type": "market_evidence"
                        if provider == "qatar_open_data"
                        else "potential_lead",
                        "provider": provider,
                        "title": record["title"],
                        "summary": record["summary"],
                        "source_url": url,
                        "dataset_id": row.get("dataset_id"),
                        "relevance": "adjacent"
                        if adjacent and not relevant
                        else "related",
                        "eligibility": "unknown",
                        "deadline": None,
                        "funding": None,
                        "retrieved_at": envelope.get("provenance", {}).get(
                            "retrieved_at"
                        ),
                        "data_status": envelope.get("provenance", {}).get("status"),
                    }
                )
            trace.append(
                {
                    "provider": provider,
                    "operation": name,
                    "query": term,
                    "page": 1,
                    "result_count": len(rows),
                    "accepted": accepted,
                    "outcome": "relevant_hits"
                    if accepted
                    else "irrelevant_hits"
                    if rows
                    else "no_hits",
                    "pagination": "additional pages not searched",
                }
            )
        if stop != "complete":
            break
        # Stop expanding after relevant publications, while preserving adjacent market evidence.
        if any(x["type"] == "potential_lead" for x in evidence):
            stop = "relevant_lead_found"
            break
    skipped = [
        {"provider": p, "status": "not_searched"}
        for p, n in (
            ("invest_qatar", "invest_qatar_searchSite"),
            ("qatar_open_data", "qatar_open_data_getDatasets"),
        )
        if n not in enabled
    ]
    skipped.extend(
        {"provider": p, "status": "not_authorized_or_rate_limited"}
        for p in sorted(blocked)
    )
    return {
        "query": planning,
        "actionable_opportunities": [],
        "potential_leads": [x for x in evidence if x["type"] == "potential_lead"],
        "market_evidence": [x for x in evidence if x["type"] == "market_evidence"],
        "reference_data": [],
        "trace": trace,
        "skipped_sources": skipped,
        "stopping_reason": stop,
        "calls": calls,
        "searched_at": datetime.now(UTC).isoformat(),
        "coverage_note": "Procurement, pilots and funding sources without enabled routes remain uncovered.",
    }
