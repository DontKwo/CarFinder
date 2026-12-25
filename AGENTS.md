# CarFinder (`carkit`): AI-Driven Vehicle Search & Deal Analysis

When the user asks to find a car ("help me find my new car"), run this repository end-to-end as an evidence-first workflow.

## Non-Negotiable Rules

1. Zero guessing: never invent MSRPs, MPG ratings, trim features, rebates, dealer fees, VINs, prices, or listing URLs.
2. Exhaustive search: search broadly across every dealer and aggregator within the user's drive radius before concluding inventory is absent.
3. Live links only: verify every listing URL returns HTTP 200 and is not sold via `scripts/verify_links.py`.
4. Privacy separation: keep all real user data, location, email settings, and outputs inside gitignored `data/personal/`, `research/personal/`, and `out/`.
5. Concise chat replies: save full comparisons, specs, sensitivity tables, and logs to `out/<profile>/report.md` and `out/<profile>/sources.md`. In chat, present a short scannable summary of top picks and links, expanding details only when asked.
6. Plain-English UX: never mention internal jargon (`SMTP`, `IMAP`, `TOML`, `JSON-LD`, `Python`, `CLI flags`) to the user. Offer simple actions (`"Would you like to view the drafted emails, edit one, or send email #1 now?"`, `"Should I watch your inbox for replies and draft follow-ups?"`).
7. Approval-gated outreach: require manual approval for each email before sending unless the user explicitly grants blanket approval.

## Workflow Skills (`.agents/skills/`)

1. `car-intake`: Gather buyer needs, location, radius, budget, new/used scope, and feature requirements; write `preferences.toml` and `market.toml`.
2. `car-research`: Verify exact model years, qualifying trims, EPA MPG, cargo, safety/reliability, and incentives into `trims.toml` and `research/<profile>/*.json`.
3. `listing-hunter`: Search exhaustively across local and regional dealers, extract real VINs/prices via `scripts/scrape_listing.py`, and verify URLs via `scripts/verify_links.py`.
4. `deal-analyzer`: Run `python -m carkit data/<profile>` to prune non-compliant cars, score OTD/TCO/value, and save `out/<profile>/report.md`.
5. `dealer-outreach`: Generate readable `.txt` and clickable `.eml` drafts, let the user review/edit/approve individual emails via `scripts/mail_manager.py`, send only approved messages, monitor replies into `quotes.toml`, and offer follow-ups.

See [docs/PLAN.md](docs/PLAN.md) and [docs/DATA_SCHEMA.md](docs/DATA_SCHEMA.md) for architecture and file schemas.
