---
name: reply-monitor
description: Check for dealer quote replies on demand, parse written OTD breakdowns safely into quotes.toml, re-rank deals, and draft Round 2 competing-quote counter-offers.
---

# Reply Monitor & Counter-Offer Loop

Monitor and parse dealer responses cleanly **only when requested by the buyer** (unless they explicitly ask for ongoing polling), update verified quote data, and prepare Round 2 follow-ups.

## Rules

- **Never poll continuously unasked**: only check the inbox when the user asks ("check for dealer replies", "any responses yet?", etc.).
- **Plain-English UX**: explain inbox checks and parsed numbers in clear buyer terms without mentioning technical protocol names (`IMAP`, `SMTP`, `TOML`, `JSON`, `regex`).
- **Verify quote math against rebate double-counting**: when a salesperson replies with an OTD total or itemized worksheet:
  - Separate **Selling Price before manufacturer rebates**, **Manufacturer rebates or promo APR**, **Dealer doc fee**, **Dealer add-ons** (`$0` vs optional protection packages), and **Sales tax + registration for the buyer's ZIP**.
  - Check whether manufacturer cash rebates are mutually exclusive with promotional financing (APR) and confirm whether doc fees or conditional rebates (military, college, loyalty) were slipped in.
- **No fabricated numbers**: log only explicitly quoted figures into `data/<profile>/quotes.toml`. Flag vague "come in for our best price" replies as needing a written breakdown before trusting them.

## Workflow

1. **Collect Dealer Replies**:
   - **Dedicated Car-Shopping Inbox (Automated)**: when email login is configured inside the Quote Outreach Mini GUI, run `python scripts/mail_manager.py check-replies data/<profile>` to scan unread replies, match sender/VINs, and extract quoted OTD, selling price, doc fee, and add-on amounts.
   - **Web Form / Browser Inbox Fallback**: if the buyer submitted dealer web contact forms and reads replies directly in Gmail/Outlook Web (without an app passcode), let them paste the dealer's email reply into chat and parse every line item directly into `data/<profile>/quotes.toml`.
2. **Record Verified Quotes (`data/<profile>/quotes.toml`)**:
   - Add or update `[[quotes]]` entries (`listing_id`, `quoted_selling_price_usd`, `quoted_otd_usd`, `rebates_included_usd`, `addons_usd`, `doc_fee_usd`, `valid_until`, `notes`, `retrieved`).
3. **Re-Rank & Compare (`python -m carkit data/<profile> --draft-emails`)**:
   - Re-run `carkit` so written dealer quotes replace estimated prices in `out/<profile>/report.md` and `out/<profile>/results.json`.
   - Summarize in concise chat output: who gave an honest written OTD vs who added hidden fees, and who now ranks #1 on Net Effective Cost.
4. **Draft Round 2 Counter-Offers**:
   - For dealers that replied above the lowest verified competing OTD (or added dealer add-ons), prepare polite Round 2 replies referencing the competing written OTD figure (without disclosing dealer identity) or asking to strip optional add-ons, then launch the Quote Outreach Mini GUI (`python scripts/mail_manager.py review data/<profile> out/<profile>/outreach_drafts`) for review and approval before sending or filling forms.
