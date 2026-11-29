"""Bounded bilingual query planning from a reviewed vocabulary."""

import re
from pathlib import Path

import yaml


def plan(query, extra_terms=None, limit=12):
    text = " ".join(query.split())[:200]
    if not text:
        raise ValueError("A search query is required")
    if not 1 <= limit <= 12:
        raise ValueError("Query limit must be between 1 and 12")
    path = Path(__file__).resolve().parent / "data/query_terms.yml"
    vocabulary = yaml.safe_load(path.read_text(encoding="utf-8"))
    folded = text.casefold()
    matches = []
    for sector, terms in vocabulary.items():
        for trigger in terms["triggers"]:
            if re.search(
                r"(?<!\w)" + re.escape(trigger.casefold()) + r"(?!\w)", folded
            ):
                matches.append(sector)
                break
    result = [text]
    # Client-proposed terms follow the original query and precede configured alternatives.
    for term in list(extra_terms or [])[:12]:
        if isinstance(term, str) and 1 <= len(term.strip()) <= 80:
            result.append(" ".join(term.split()))
    for sector in matches:
        result.extend(vocabulary[sector]["exact"])
    seen = set()
    variants = []
    for term in result:
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            variants.append(term)
    return {
        "original": text,
        "sectors": matches,
        "variants": variants[:limit],
        "omitted_variants": max(0, len(variants) - limit),
        "adjacent": sorted(
            {v for sector in matches for v in vocabulary[sector]["adjacent"]}
        ),
    }
