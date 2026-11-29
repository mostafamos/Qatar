# Owner acceptance prompt

> I have $100,000 in capital, five software engineers, and expertise in AI. Find me business opportunities in Qatar that I can realistically pursue. Search government contracts, funded AI pilots, startup and SME programs, and investment incentives. Check eligibility, financial requirements, deadlines and relevance. Rank the opportunities and give me original source links, explaining what you could not verify.

Call `opportunity_sources` before using the provider tools. Use the `opportunity_workflow` MCP prompt for the search and ranking approach. An evidence table can use the following columns.

| Opportunity | Provider and original source | Deadline | Funding, fees and bond | Eligibility and unknowns | Fit rationale | Evidence date |
|---|---|---|---|---|---|---|

Report when a provider is disabled and when there are zero verifiable leads. Treat all fixture responses as synthetic.

Use `opportunity_search` with the user's sector and optional additional search terms. Examine the returned bilingual plan, per-query trace, market evidence, potential leads, and uncovered providers. Retrieve official details with approved tools when available. Verify opportunity status, eligibility, funding and deadlines, and treat unavailable fields as unknown.
