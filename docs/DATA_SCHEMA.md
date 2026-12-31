# Data Schema Reference (`data/<profile>/`)

Each search profile lives in `data/<profile>/` (use `data/personal/` for real searches; it is gitignored). Any numeric field may be a scalar (`38500`) or an uncertainty table (`{ v = 38500, lo = 37500, hi = 39500 }`).

## 1. `preferences.toml`

Buyer constraints, weights, and ownership assumptions.

- `[buyer]`: `profile_name`, `buyer_name` (optional sign-off name), `buyer_phone` (optional), `include_phone` (bool, optional), `home_city`, `home_state`, `home_zip`, `max_drive_hours`, `max_drive_miles`, `value_of_time_usd_hr`, `travel_cost_per_mile`
- `[scope]`: `condition` (`"new"`, `"used"`, `"both"`), `min_year`, `max_year`, `max_mileage`, `max_otd_usd`, `target_otd_usd`, `annual_miles`, `horizon_years`
- `[financing]`: `mode` (`"cash"`, `"finance"`, `"compare"`), `down_payment_usd`, `apr_credit_union`, `term_months`
- `[features]`:
  - `required = ["hybrid", "awd", "360_camera", "leather_or_synthetic"]`
  - `preferred = ["ventilated_seats", "heated_steering_wheel", "hud", "panoramic_sunroof", "wireless_carplay"]`
- `[weights]`: relative weights summing near 1.0 (`tco`, `otd`, `mpg`, `interior_quality`, `cargo_space`, `features`, `distance_convenience`)

## 2. `market.toml`

Jurisdiction tax/registration rules, fuel costs, and negotiation baselines.

- `[tax]`: `sales_tax_rate`, `motor_vehicle_tax_rate`, `trade_in_tax_credit` (bool), `tax_rebates_before_tax` (bool)
- `[fees]`: `doc_fee_cap_usd`, `registration_first_year_usd`, `hybrid_or_ev_annual_fee_usd`
- `[fuel]`: `regular_usd_gal`, `premium_usd_gal`, `electricity_usd_kwh`
- `[negotiation]`: `target_discount_new_pct`, `target_discount_used_pct`, `high_days_on_market_bonus_pct`

## 3. `trims.toml`

Verified model/trim encyclopedia (`[[trims]]` array of tables). Every entry maps to `research/<profile>/*.json` IDs.

- `id`, `make`, `model`, `year`, `trim`, `drivetrain`, `powertrain`
- `msrp_usd`, `destination_usd`, `oem_cash_rebate_usd`, `promo_apr`, `promo_term_months`
- `mpg_city`, `mpg_highway`, `mpg_combined`, `fuel_type`
- `cargo_behind_2nd_cuft`, `cargo_max_cuft`, `interior_score` (1-10 evidence-backed), `reliability_score` (1-10)
- `features = [...]` (canonical tags matching `preferences.toml`), `research_refs = [...]`, `spec_url`, `retrieved`

## 4. `listings.toml`

Verified live vehicles (`[[listings]]` array of tables).

- `id`, `trim_id` (links to `trims.toml`), `condition` (`"new"` or `"used"`), `year`, `vin`, `stock_number`
- `dealer_name`, `dealer_city`, `dealer_state`, `dealer_email`, `distance_miles`, `drive_hours`
- `msrp_usd`, `asking_price_usd`, `dealer_discount_usd`, `dealer_addons_usd`, `doc_fee_usd`, `rebates_usd`
- `asking_includes_rebates` (bool, optional: set `true` when `asking_price_usd` already subtracts OEM cash rebates), `asking_includes_doc_fee` (bool, optional)
- `mileage`, `exterior_color`, `interior_color`, `days_on_market`, `in_transit` (bool)
- `url`, `url_status` (integer, must be `200` to pass verification), `retrieved` (ISO date)

## 5. `quotes.toml` (optional)

Dealer email responses (`[[quotes]]`) overriding `listings.toml` asking prices with hard OTD numbers (`listing_id`, `quoted_selling_price_usd`, `quoted_otd_usd`, `rebates_included_usd`, `addons_usd`, `doc_fee_usd`, `valid_until`, `notes`, `retrieved`).

## 6. `search_log.toml` (optional, recommended)

Search coverage and vehicle-funnel audit log verifying which dealerships within the search radius were checked and why non-matching inventory was discarded.

- `[summary]`: `radius_miles`, `radius_hours`, `region_covered`, `last_checked`, `all_regional_brands_checked` (bool)
- `[[dealers]]`: `dealer_name`, `brand`, `city`, `state`, `distance_miles`, `drive_hours`, `inventory_url`, `vehicles_scanned`, `vehicles_matching`, `vehicles_discarded`, `discard_reasons`, `contact_method`, `notes`

## Related Documentation

- [Project Overview](../README.md)
- [CarFinder Automation Plan](PLAN.md)
