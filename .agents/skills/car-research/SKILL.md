---
name: car-research
description: Verify vehicle trims, official specs, EPA MPG, cargo volume, safety/reliability, and OEM rebates/APR offers into trims.toml and research/*.json. Use before searching dealer listings.
---

# Car Research

Build a verified model-and-trim matrix from primary manufacturer, EPA, and safety sources.

## Evidence Rules

- Never guess trim equipment, MSRP, destination charges, cargo cubic feet, or incentives.
- Record every fact in `research/<profile>/*.json` with `id`, `topic`, `item`, `value`, `unit`, `low`, `high`, `kind` (`published` | `quote` | `listing` | `estimate`), `source_name`, `url`, `retrieved`, `confidence`, and `assumptions`.
- Verify whether required features (such as 360-degree camera or AWD) are standard on a trim or require an option package; model each qualifying package separately in `trims.toml` if needed.

## Workflow

1. Check user shortlist models plus 1 to 3 high-value alternatives that satisfy all required features. Explicitly disqualify popular rivals that lack a must-have feature with citation proof.
2. Fetch official OEM spec pages (using `extract_web_content` or `search_web`) for MSRP, destination fee, drivetrain, seating material, cargo space (behind 2nd row and max), and camera/tech packages.
3. Verify EPA city/highway/combined MPG on `fueleconomy.gov` or official OEM spec sheets for the exact AWD/trim weight class.
4. Check active OEM customer cash, loyalty/military/grad incentives, and promotional APR for the buyer's ZIP. Record program expiry, qualifying VINs, required financing, and what stacks. Separate dealer discounts and documented factory-to-dealer programs from buyer rebates. Leave unpublished dealer money unknown.
5. Score interior feel and reliability transparently using cited owner/press reviews (Consumer Reports, Edmunds, Car and Driver, IIHS, NHTSA) and save `data/<profile>/trims.toml`.
