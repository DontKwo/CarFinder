---
name: car-intake
description: Interview the buyer for car search constraints, ask make-or-break questions when missing, and populate preferences.toml and market.toml. Use at the start of any car search.
---

# Car Intake

Capture the buyer's hard constraints, feature priorities, location, and financing setup without asking redundant questions.

## Workflow

1. Extract every constraint already stated by the user (location, drive radius, budget, new vs used, powertrain, models, must-have features, nice-to-haves, ownership horizon).
2. Ask only make-or-break questions that change vehicle pruning or tax calculations:
   - Home city/ZIP and max drive time or distance.
   - New, used/CPO, or both; hard Out-The-Door (OTD) ceiling.
   - Non-negotiable features (`awd`, `360_camera`, `leather_or_synthetic`, towing, 3rd row, CarPlay).
   - Purchase or lease, timeline and flexibility, and acceptable colors or substitutions if they affect the search.
   - Cash or financing, and whether there is a trade. Ask privately for approximate financing terms or trade mileage and condition only when they matter. Do not collect sensitive credit identifiers.
   - Annual miles and expected years of ownership (for fuel/TCO weighting).
   - Preferred sign-off name (`buyer_name`) and whether to omit phone numbers (`include_phone = false`) in dealer quote drafts.
3. Select the profile folder:
   - Use `data/personal/` for any real user search (gitignored).
   - Never place personal location, budget, or VINs in `data/sample_profile/`.
4. Verify local tax rate, motor-vehicle add-on tax, doc-fee cap, registration/hybrid fees, and local fuel prices from official state DOR/DOL and AAA/EIA sources before writing `market.toml`.
5. Write `data/<profile>/preferences.toml` and `data/<profile>/market.toml` matching [DATA_SCHEMA.md](../../../docs/DATA_SCHEMA.md).
