---
name: listing-hunter
description: Exhaustively discover, scrape, and verify live vehicle listings across all reachable dealers and aggregators within the buyer's drive radius with HTTP 200 URLs.
---

# Listing Hunter

Search deeply and exhaustively across OEM locators, dealership websites, and aggregators inside the drive radius so no strong deal is missed.

## Hard Rules

- Never fabricate a VIN, stock number, dealer price, or URL.
- Search broadly across every city and major dealer group inside `max_drive_hours` / `max_drive_miles`, including new, CPO, and used when eligible. For a time limit, use road routes and flag boundary cases; straight-line distance and an assumed highway speed are insufficient. Count blocked inventory and unverified rosters as coverage gaps, not as empty stores.
- Every listing in `data/<profile>/listings.toml` must point to a real vehicle detail page (VDP) checked during the current run.
- Confirm exact trim, drivetrain, and packages (avoiding misclassified lower trims or gas-only VINs).
- Check whether the dealer's advertised price already subtracts rebates or includes the doc fee (`after_incentives_detected` in `scrape_listing.py`). Set `asking_includes_rebates = true` or `asking_includes_doc_fee = true` in `listings.toml` so discounts and incentives are never subtracted twice.

## Workflow

1. Enumerate every city and brand dealership within `max_drive_hours` of `home_zip`, plus national/regional aggregators.
2. Query OEM inventory endpoints and dealer inventory pages using `extract_web_content`, `search_web`, and `python scripts/scrape_listing.py <url>` (parses Schema.org JSON-LD `Vehicle`/`Offer` and HTML metadata).
3. Collect all qualifying units, including high asking prices on otherwise eligible stock. A high asking price is not a final quote. For a bidding round, prioritize live same-year/trim inventory at distinct stores, especially unsold stock with room to improve. Record VIN, stock number, MSRP, discount, add-ons, doc fee, mileage, colors, days on market, and URL.
4. Log **every dealership checked** into `data/<profile>/search_log.toml` (`dealer_name`, `brand`, `city`, `state`, `distance_miles`, `drive_hours`, `inventory_url`, `vehicles_scanned`, `vehicles_matching`, `vehicles_discarded`, `discard_reasons`, `notes`) and include a `[summary]` block (`radius_miles`, `radius_hours`, `region_covered`, `all_regional_brands_checked`) so you can verify zero major regional stores were skipped and report exact search coverage + discard totals.
5. Run `python scripts/verify_links.py data/<profile>/listings.toml --update` to verify HTTP 200 status and detect soft-404/sold notices before scoring.
