# CarFinder Automation Plan & Architecture

This document defines the end-to-end system so any user can hand this repository to an AI and say `"help me find my new car"` for new or used vehicles, with specified or open-ended preferences.

## 1. End-to-End Pipeline

```text
User Prompt ("help me find my new car")
  |
  v
[1] car-intake         -> Interactive make-or-break Q&A -> preferences.toml + market.toml
  |
  v
[2] car-research       -> OEM specs, EPA MPG, IIHS/NHTSA, rebates, local tax -> trims.toml + research/*.json
  |
  v
[3] listing-hunter     -> Scrape OEM/dealer/aggregator inventory + HTTP 200 check -> listings.toml
  |
  v
[4] deal-analyzer      -> python -m carkit data/<profile> -> Prune log, OTD, TCO, negotiation targets, report.md
  |
  v
[5] dealer-outreach    -> Consolidated OTD drafts -> Mini GUI review & form-limit verify -> Send or pre-fill
  |
  v
[6] reply-monitor      -> On-demand reply parsing into quotes.toml -> Re-rank & draft Round 2 counters
```

## 2. How the AI Handles Any Buyer Scenario

### New vs Used vs Mixed Search
- New cars: match exact model year + trim + factory packages against OEM configurators and dealer stock, applying manufacturer cash rebates and promo APRs.
- Used / CPO cars: apply mileage caps, accident/title filters, warranty remaining, and age-adjusted depreciation; verify vehicle history availability and trim equipment (avoiding base trims mislabeled by dealer aggregators).
- Open-ended buyers ("I want a reliable hybrid under $40k"): AI uses `car-intake` to ask targeted make-or-break questions (body style, AWD need, must-have tech, location, max drive hours, cash vs finance) and proposes 3 to 5 evidence-backed candidates before scraping listings.

### Make-or-Break Question Policy
Ask the user only when an unstated preference changes pruning or tax math:
1. Home ZIP/city and max drive time or distance willing to travel for a better deal.
2. New, used/CPO, or both; hard ceiling on OTD price or monthly payment.
3. Non-negotiable features (AWD, 360 camera, leather/leatherette, towing, third row, ventilated seats, CarPlay/Android Auto).
4. Payment method (cash vs finance down payment, term, pre-approved APR) and whether a trade-in is involved.
5. Annual mileage and ownership horizon (years) so TCO weights MPG accurately.

## 3. Data Integrity & Anti-Hallucination Controls

1. Every numeric claim in `research/<profile>/*.json` carries `kind` (`quote`, `published`, `listing`, `estimate`), `source_name`, `url`, `retrieved` (ISO date), and `confidence`.
2. `carkit` rejects or flags `listings.toml` entries missing `url`, `vin` or `stock_number`, or `verified_http_status == 200`.
3. `scripts/verify_links.py` checks every URL for HTTP 200 and scans page text for soft-404 markers (`"no longer available"`, `"vehicle has been sold"`, `"page not found"`).
4. `scripts/scrape_listing.py` extracts Schema.org JSON-LD (`Vehicle`, `Car`, `Offer`, `Product`) and structural HTML via `scrapling` (when available) or stdlib fallback so prices and VINs come directly from page markup.

## 4. Analytical Model (`carkit`)

### Hard Pruning (With Explicit Reasons)
Every listing is checked against `preferences.toml` and `trims.toml`:
- `missing_feature`: listing trim lacks a required feature (e.g., `360_camera` or `awd`).
- `over_budget_otd`: computed OTD exceeds `max_otd_usd`.
- `too_far`: dealer drive hours exceed `max_drive_hours` or miles exceed `max_drive_miles`.
- `over_mileage` / `year_out_of_range`: fails used-car bounds.
- `unverified_listing`: `url_status != 200` or flagged sold/stale.

### Scoring & Net Value Math
For surviving listings, `carkit` calculates:
- **Exact OTD**: `asking_price - oem_rebates + dealer_addons + doc_fee + taxable_fees_tax + non_taxable_reg_fees`.
- **Target Negotiation OTD**: estimates realistic discount from days-on-market, local stock depth, and `market_discount_pct` (`{v, lo, hi}`), minus `travel_cost` (`2 * miles * per_mile_cost + 2 * drive_hours * value_of_time_usd_hr`).
- **Ownership TCO (`horizon_years`)**: `effective_otd + finance_interest + fuel_cost(mpg, annual_miles, fuel_price) + insurance_delta + maintenance_delta - expected_resale`.
- **Composite Score**: normalized weighted rank combining Net Effective Cost (TCO + distance hassle), MPG efficiency, Cargo/Space fit, Interior/Feature quality, and Deal Leverage.

### Sensitivity & Run-to-Run Diff
Each run copies previous `out/<profile>/results.json` to `results.prev.json` and reports rank/price changes plus one-at-a-time sensitivity swings (fuel price, annual miles, achieved dealer discount, loan APR, ownership horizon).

## 5. Automated Dealer Outreach & Reply Loop

1. `carkit` writes itemized, dealer-consolidated OTD quote request drafts under `out/<profile>/outreach_drafts/` as `.txt` previews, `.eml` one-click mail files, and `.json` records (using `buyer_name` and optional `buyer_phone` from `preferences.toml`), and logs dealership search coverage and vehicle funnel stats (see [DATA_SCHEMA.md](DATA_SCHEMA.md) -> `Search Coverage & Funnel Audit` in the report). Pass `--conquest` to include leading higher-MSRP brands framed with competitive OTD benchmarks, or `--top N` / `--all-drafts` for broader outreach.
2. `scripts/mail_manager.py review` launches a compact local Quote Outreach Mini GUI (`outreach_ui.html` / `.js` / `.css`) where buyers can view all drafts, edit text (with `listing_id`-checked saves preventing cross-draft overwrites), skip dealers (both in footer and inside the mapping modal), update Contact Info live (`First Name`, `Last Name`, `Reply Email`, `Phone`, plus toggles to omit phone from message text and only fill optional/required Phone fields when required), check inbox replies on demand (**Check Replies**), view competing-quote wait advisories, compose **Round 2 / Counter / Follow-Up** emails right inside the same window, enter AI revision notes, open 1-click signup/2-Step/App Password pages for a fresh car-shopping email, verify/connect mail login, or queue contact-form dealers via a single `Verify & Fill Form` action backed by `scripts/form_helper.py` (with cookie-consent dismissal before modal reveals, `focusin`/`focusout` + async token/AJAX readiness waits before clicking Submit, native alert/permission handling, frozen-page timeout checks + manual stop, sequential server-side queue, and a prompt to continue queued submissions in the background or cancel all when closing). Calling `scripts/mail_manager.py close` exits any active review window before AI edits.
3. `scripts/mail_manager.py check-replies` (guided by `reply-monitor` and `dealer-negotiation`) runs on demand (via **Check Replies** in the Mini GUI or CLI), reading both plain-text and HTML dealer replies, matching VINs/dealer domains across email-sent and contact-form drafts, logging OTD breakdowns into `data/<profile>/quotes.toml`, re-ranking deals, and drafting threaded (`In-Reply-To`) Round 2 counter-offers in the same Mini GUI while warning against premature replies when peer dealers haven't answered yet.

## Related Documentation

- [Project Overview](../README.md)
- [Data Schema Reference](DATA_SCHEMA.md)
