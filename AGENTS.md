# CarFinder (`carkit`): AI-Driven Vehicle Search & Deal Analysis

When the user asks to find a car ("help me find my new car"), run this repository end-to-end as an evidence-first workflow.

## Non-Negotiable Rules

1. Zero guessing: never invent MSRPs, MPG ratings, trim features, rebates, dealer fees, VINs, prices, or listing URLs.
2. No price double-counting: check whether a dealer's advertised price already subtracts dealer discounts, manufacturer rebates, or doc fees (`asking_includes_rebates`, `asking_includes_doc_fee`).
3. Exhaustive search: search broadly across every dealer and aggregator within the user's drive radius before concluding inventory is absent.
4. Live links only: verify every listing URL returns HTTP 200 and is not sold via `scripts/verify_links.py`.
5. Privacy separation: keep all real user data, location, email settings, and outputs inside gitignored `data/personal/`, `research/personal/`, and `out/`.
6. Concise chat replies: save full comparisons, specs, sensitivity tables, and logs to `out/<profile>/report.md` and `out/<profile>/sources.md`. In chat, present a short scannable summary of top picks and links, expanding details only when asked.
7. Plain-English UX: never mention internal jargon (`SMTP`, `IMAP`, `TOML`, `JSON-LD`, `Python`, `CLI flags`) to the user. Before popping up the review window or email sign-in, briefly explain in plain words what is opening and why.
8. Dedicated email recommendation: advise creating a fresh car-shopping email with built-in 1-click signup and login controls inside the Quote Outreach Mini GUI so dealers cannot spam the user's main inbox and the AI never touches their primary inbox.
9. Pop-up review & AI revision loop: launch `scripts/mail_manager.py review` automatically so the user can browse, edit, verify contact-form box mappings and character limits (`maxlength`), provide a required phone number when a dealer form mandates it, approve, connect email, and send or auto-fill forms in one window; run `scripts/mail_manager.py close` whenever editing drafts in response to user feedback, then re-open cleanly. Form automation (`scripts/form_helper.py`) must dismiss cookie banners before clicking CTA modals, wait for deferred scripts (`readyState` settled), fire `focusin`/`focusout` events, wait for async lead-token/AJAX readiness before clicking Submit, guard draft saves by `listing_id`, and only mark a form `sent` after post-submit page confirmation.
10. On-demand reply checking: only check the inbox or parse dealer replies via the `reply-monitor` skill when the user asks (unless they explicitly request continuous monitoring).

## Workflow Skills (`.agents/skills/`)

1. `car-intake`: Gather buyer needs, location, radius, budget, new/used scope, and feature requirements.
2. `car-research`: Verify exact model years, qualifying trims, EPA MPG, cargo, safety/reliability, and incentives.
3. `listing-hunter`: Search exhaustively across local and regional dealers, guard against rebate double-counting, and verify HTTP 200 URLs.
4. `deal-analyzer`: Run `python -m carkit data/<profile>` to prune non-compliant cars, score OTD/TCO/value, and save `out/<profile>/report.md`.
5. `dealer-outreach`: Consolidate same-dealer vehicles, verify contact form box mappings/limits in-app, show drafts for edit/approval, guide fresh email setup, and send or pre-fill only approved requests.
6. `reply-monitor`: Check dedicated inbox or parse pasted dealer email replies on demand, update `quotes.toml`, re-rank deals, and draft Round 2 counter-offers.

See [docs/PLAN.md](docs/PLAN.md) and [docs/DATA_SCHEMA.md](docs/DATA_SCHEMA.md) for architecture and file schemas.
