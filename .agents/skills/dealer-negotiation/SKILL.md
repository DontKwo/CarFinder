---
name: dealer-negotiation
description: Multi-round dealer negotiation, competitive quote leverage, cross-brand conquest anchoring, wait-timing discipline, rebate-vs-APR arbitrage, and proactive deal tactics.
---

# Dealer Negotiation & Leverage Playbook

Use real competing quotes and market leverage systematically across every contacted dealer inside the same Quote Outreach Mini GUI, never wasting leverage by rushing or guessing.

## Core Timing & Discipline Rules

1. **Wait before sending counter-offers**: When multiple dealers were contacted and some haven't replied yet (or replied only with automated acknowledgments / phone requests), advise the buyer **not** to fire instant Round 2 counters. Wait 24-48 business hours until at least 2 written OTD breakdowns arrive so the lowest real number anchors every counter-offer.
2. **Deflect phone calls back to writing**: When a CRM concierge or BDC rep asks for a quick phone call (instead of emailing numbers), reply politely inside the Mini GUI (`Draft Email-Only Reply`) insisting on itemized written OTD numbers by email before taking any calls or visiting.
3. **Never name competing salespeople or expose private threads**: Reference competing written OTD figures cleanly (*"I currently have a written competing OTD quote at $X on a comparable vehicle..."*) while keeping buyer contact info and competitor details private.

## Negotiation Plays to Apply Automatically

1. **Cross-Brand Conquest Anchoring (`--conquest`)**:
   - Even if a higher-MSRP brand (e.g., Toyota RAV4 Hybrid XSE/Limited) ranks below lower-priced rivals (Kia Sportage Hybrid SX-Prestige / Hyundai Tucson Hybrid Limited), include leading dealers for that brand when authorized and send competitive anchor emails: share the real lower benchmark OTD range honestly and ask whether their team can sharpen selling price and remove add-ons to close the gap.
2. **Inventory Age & Transit Targeting (`days_on_market`, `in_transit`)**:
   - Prioritize quoting the longest-sitting units (`>= 45-180 days on market`, where dealer floorplan interest hurts most) and identical incoming/in-transit VINs (`in_transit = true`) alongside competing volume stores in larger metro areas.
3. **Same-Trim Intra-Brand Bidding War**:
   - Always contact 3+ competing stores carrying the exact same model/trim (including out-of-county/regional volume stores inside `max_drive_miles`) so you get genuine cross-store spread rather than one dealer's fixed sheet.
4. **Rebate Cash vs. Promotional APR + Credit Union Arbitrage**:
   - Compute both options explicitly in `carkit`: manufacturer subvented APR (e.g. `0.9%` / `2.9%` when forfeiting `$750-$1,750` cash) vs. taking cash rebate + external pre-approved credit union APR. Ask dealers to confirm buy-rate APR (no F&I rate markup) and verify whether financing with the dealer unlocks extra bonus cash before deciding whether to refinance or pay off early (verify zero prepayment penalty).
5. **Membership, Affiliate, & Loyalty Checks**:
   - Prompt/check eligible Costco Auto Program, employer/college grad, military, conquest, or brand loyalty cash **separately** from universal dealer discounts so salespeople don't quietly bake conditional rebates into "selling price".
6. **Out-of-State Tax & Add-On Guards**:
   - For tax-free neighbor states (e.g. Oregon dealers selling to Washington buyers), always calculate home-ZIP registration/sales tax inside `carkit` so out-of-state offers aren't artificially favored, and demand `$0` optional dealer add-ons (nitrogen, etching, LoJack, paint sealant) in writing before placing a refundable deposit.
7. **End-of-Month / End-of-Week Timing & Deposit Lock**:
   - Remind the buyer when closing in the final 3-5 days of the month or quarter strengthens discount willingness, and obtain a **signed itemized buyer's order (all fees, VIN, $0 add-ons)** before leaving any refundable credit-card hold for a >1-hour drive.

## Mini GUI & Skill Integration

- Pull all dealer replies into the same Quote Outreach Mini GUI via **Check Replies** (`python scripts/mail_manager.py check-replies data/<profile>`).
- Generate competitive Round 2 counters or phone-deflection email replies using **Draft Counter / Follow-Up** inside the Mini GUI (`/api/draft/compose-followup`), which pulls live competing OTD numbers from `quotes.toml` while warning if peer dealers haven't replied yet.
- Never send any reply or follow-up automatically without explicit buyer review and approval inside the Mini GUI or chat.
