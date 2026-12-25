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
   - **Dedicated Car-Shopping Inbox (Automated or 1-Click in Mini GUI)**: when email login is configured, click **Check Replies** inside the Quote Outreach Mini GUI (or run `python scripts/mail_manager.py check-replies data/<profile>`). It reads both plain-text and HTML-only dealer emails, matches VINs/dealer domains across email-sent and contact-form-submitted drafts, saves reply excerpts + `Reply-To` addresses back onto each draft, and logs extracted OTD/selling/doc/add-on figures into `data/<profile>/quotes.toml`.
   - **Web Form / Browser Inbox Fallback**: if the buyer reads replies directly in Gmail/Outlook Web without an app passcode, let them paste the dealer's email reply into chat and parse every line item directly into `data/<profile>/quotes.toml`.
2. **Wait-Timing Discipline Before Countering**:
   - Do **not** advise immediate Round 2 counter-offers if several contacted dealers haven't replied yet or replies only ask for a phone call. Recommend waiting for peer written OTD quotes first, while offering a polite **Draft Email-Only Reply** for phone-deflection messages.
3. **Record Verified Quotes (`data/<profile>/quotes.toml`)**:
   - Add or update `[[quotes]]` entries (`listing_id`, `quoted_selling_price_usd`, `quoted_otd_usd`, `rebates_included_usd`, `addons_usd`, `doc_fee_usd`, `valid_until`, `notes`, `retrieved`).
4. **Re-Rank & Draft Competitive Counters in the Same Mini GUI**:
   - Re-run `python -m carkit data/<profile> --draft-emails --conquest` so written dealer quotes replace estimated prices in `out/<profile>/report.md` and `out/<profile>/results.json`.
   - Use **Draft Counter / Follow-Up** inside the Quote Outreach Mini GUI (following `dealer-negotiation`) to generate competing-OTD counter-offers (`Re: ...` threaded replies when `to_email` is populated, or web-form text otherwise) so every Round 1 quote request, reply, follow-up, and Round 2 counter lives cleanly in one review window for explicit approval before sending.
