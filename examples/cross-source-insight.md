# Cross-source insight prompt

> Use Qatar Opportunity MCP to investigate **[objective]** for **[team, capital, and operating constraints]**. Retrieve the current `opportunity_workflow` prompt and call `opportunity_sources`. Review every enabled tool and record what it can contribute. Call relevant tools with their declared inputs and explain why you skipped the rest.
>
> Search for candidates first, then use detail tools and original source links to confirm eligibility, fees, funding, and deadlines. Use market indicators and dated currency conversions to test feasibility, with source and date. Rank opportunities by fit, urgency, affordability, and evidence quality. Separate closed, synthetic, and unverified items. Report tools used, errors, and categories the MCP could not cover.

Each discovery refresh generates `opportunity-prompt.md` alongside the registry files. The MCP's `opportunity_workflow` prompt also builds its catalog from the currently loaded registry.
