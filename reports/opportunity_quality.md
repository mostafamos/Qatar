# Opportunity search quality

The local opportunity_search tool plans up to 12 unique English and Arabic queries, preserves the original query, and searches the enabled Invest Qatar and Qatar Open Data catalog routes. Each provider receives one page per query, with at most 30 calls and 60 seconds. Searches stop when a relevant publication is found, when a budget expires, or when all variants are attempted. Denials and rate limits pause that provider. The trace records each attempted query and outcome, and identifies disabled routes.

Publication hits are potential leads pending official confirmation of sponsor, status, eligibility, and application details. Dataset metadata is market evidence and never counts as an opportunity or retrieved data row. No live tender, pilot, grant, or startup funding feed is enabled. The search currently has no record-level semantic extraction, automatic eligibility determination, cross-source deduplication, ranking, second-page retrieval, or records access. These gaps prevent the Section 7A commercial viability gate from passing.

A 2026-11-29 owner-provided log reported successful USD/QAR, Invest Qatar gaming search, Qatar catalog gaming search, and dataset metadata calls. It did not retrieve opportunities or dataset records. These observations remain separate from the spec audit. Live testing for this enhancement has not been run.
