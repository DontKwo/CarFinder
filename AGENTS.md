# CarFinder (`carkit`): AI-Driven Vehicle Search & Deal Analysis

When the user asks to find a car ("help me find my new car"), run this repository end-to-end as an evidence-first workflow.

## Non-Negotiable Rules

1. Zero guessing: never invent MSRPs, MPG ratings, trim features, rebates, dealer fees, VINs, prices, or listing URLs.
2. No price double-counting: check whether a dealer's advertised price already subtracts dealer discounts, manufacturer rebates, or doc fees (`asking_includes_rebates`, `asking_includes_doc_fee`).
3. Exhaustive search: search broadly across every dealer and aggregator within the user's drive radius before concluding inventory is absent.
4. Live links only: verify every listing URL returns HTTP 200 and is not sold via `scripts/verify_links.py`.
5. Privacy separation: keep all real user data, location, email settings, and outputs inside gitignored `data/personal/`, `research/personal/`, and `out/`.
6. Concise chat replies: save full comparisons, specs, sensitivity tables, and logs to `out/<profile>/report.md` and `out/<profile>/sources.md`. In chat, present a short scannable summary of top picks and links, expanding details only when asked.
7. Plain-English UX: never mention internal jargon (`SMTP`, `IMAP`, `TOML`, `JSON-LD`, `Python`, `CLI flags`) to the user. Before triggering any email sign-in or signup popup, briefly explain in plain words what is opening and why.
8. Dedicated email recommendation: always advise creating a fresh car-shopping email (and offer to open account creation) so dealers cannot spam the user's main inbox and the AI never accesses their primary inbox.
9. One-by-one draft approval: show each email draft individually and wait for the user to approve, edit, or skip it before sending and moving to the next (send all at once only when explicitly asked).
10. On-demand reply checking: only check the inbox for dealer replies when the user asks, unless they explicitly request continuous monitoring.

## Workflow Skills (`.agents/skills/`)

1. `car-intake`: Gather buyer needs, location, radius, budget, new/used scope, and feature requirements.
2. `car-research`: Verify exact model years, qualifying trims, EPA MPG, cargo, safety/reliability, and incentives.
3. `listing-hunter`: Search exhaustively across local and regional dealers, guard against rebate double-counting, and verify HTTP 200 URLs.
4. `deal-analyzer`: Run `python -m carkit data/<profile>` to prune non-compliant cars, score OTD/TCO/value, and save `out/<profile>/report.md`.
5. `dealer-outreach`: Show drafts one by one for edit/approval, guide fresh email setup, send only approved messages, and check replies on request.

See [docs/PLAN.md](docs/PLAN.md) and [docs/DATA_SCHEMA.md](docs/DATA_SCHEMA.md) for architecture and file schemas.
