"""Prune non-compliant vehicles with stated reasons and rank surviving deals."""

from typing import Any

from carkit.loan import compare_financing, compute_otd
from carkit.negotiation import compute_negotiation_targets, compute_travel_cost, latest_quotes, quote_breakdown_gaps, quote_conditions
from carkit.tco import estimate_tco


def _trim_map(trims: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(trim["id"]): trim for trim in trims if trim.get("id")}


def _check_constraints(
    listing: dict[str, Any],
    trim: dict[str, Any] | None,
    prefs: dict[str, Any],
    otd_usd: float,
    require_verified_urls: bool,
) -> list[str]:
    reasons: list[str] = []
    if trim is None:
        return [f"unknown_trim:{listing.get('trim_id', 'missing')}"]

    scope = prefs.get("scope", {})
    buyer = prefs.get("buyer", {})
    req_features = set(prefs.get("features", {}).get("required", []))
    trim_features = set(trim.get("features", [])) | set(listing.get("extra_features", []))

    missing = sorted(req_features - trim_features)
    for feat in missing:
        reasons.append(f"missing_feature:{feat}")

    cond = str(scope.get("condition", "both")).lower()
    list_cond = str(listing.get("condition", "new")).lower()
    if cond != "both" and list_cond != cond:
        reasons.append(f"condition_mismatch:{list_cond}!={cond}")

    year = int(listing.get("year", trim.get("year", 0)))
    if year < int(scope.get("min_year", 1990)) or year > int(scope.get("max_year", 2035)):
        reasons.append(f"year_out_of_range:{year}")

    max_miles = float(scope.get("max_mileage", 200000))
    if float(listing.get("mileage", 0)) > max_miles:
        reasons.append(f"over_mileage:{listing.get('mileage')}")

    max_hrs = float(buyer.get("max_drive_hours", 99.0))
    if float(listing.get("drive_hours", 0.0)) > max_hrs:
        reasons.append(f"too_far_hours:{listing.get('drive_hours')}h>{max_hrs}h")

    max_dist = float(buyer.get("max_drive_miles", 9999.0))
    if float(listing.get("distance_miles", 0.0)) > max_dist:
        reasons.append(f"too_far_miles:{listing.get('distance_miles')}mi>{max_dist}mi")

    max_otd = float(scope.get("max_otd_usd", 1e9))
    if otd_usd > max_otd:
        reasons.append(f"over_budget_otd:${otd_usd:,.0f}>${max_otd:,.0f}")

    url = str(listing.get("url", "")).strip()
    status = int(listing.get("url_status", 0))
    if not url:
        reasons.append("missing_url")
    elif require_verified_urls and status != 200:
        reasons.append(f"unverified_url:status={status}")
    elif status in (404, 410) or listing.get("sold", False):
        reasons.append(f"dead_or_sold_listing:status={status}")

    return reasons


def _resolve_pricing(
    listing: dict[str, Any],
    trim: dict[str, Any],
    quote: dict[str, Any] | None,
    fees_cfg: dict[str, Any],
) -> tuple[float, float, float, float, float, list[str]]:
    """Resolve selling price, rebates, add-ons, and doc fee while guarding against double-counting."""
    warnings: list[str] = []
    asking = float(listing.get("asking_price_usd", trim.get("msrp_usd", 0.0)))
    msrp = float(listing.get("msrp_usd", trim.get("msrp_usd", asking)))
    addons = float(listing.get("dealer_addons_usd", 0.0))
    doc_fee = float(listing.get("doc_fee_usd", fees_cfg.get("doc_fee_cap_usd", 200.0)))
    rebates = float(listing.get("rebates_usd", trim.get("oem_cash_rebate_usd", 0.0)))
    dealer_discount = float(listing.get("dealer_discount_usd", 0.0))

    if quote:
        asking = float(quote.get("quoted_selling_price_usd", asking))
        addons = float(quote.get("addons_usd", 0.0))
        doc_fee = float(quote.get("doc_fee_usd", doc_fee))
        rebates = float(quote.get("rebates_included_usd", rebates))
        if quote.get("quoted_otd_usd"):
            return msrp, asking, rebates, addons, doc_fee, warnings

    if bool(listing.get("asking_includes_doc_fee", False)):
        asking = max(0.0, asking - doc_fee)
        warnings.append("adjusted_asking_for_included_doc_fee")

    explicit_flag = listing.get("asking_includes_rebates")
    if explicit_flag is True:
        if rebates > 0.0:
            warnings.append(f"rebates_already_in_asking:${rebates:,.0f}")
        rebates = 0.0
    elif explicit_flag is None and rebates > 0.0 and msrp > 0.0 and asking < msrp:
        implied_off = msrp - asking
        if dealer_discount > 0.0 and abs(implied_off - (dealer_discount + rebates)) <= 100.0 or dealer_discount == 0.0 and abs(implied_off - rebates) <= 100.0:
            warnings.append(f"auto_blocked_rebate_double_count:${rebates:,.0f}")
            rebates = 0.0

    return msrp, asking, rebates, addons, doc_fee, warnings


def _evaluate_one(
    listing: dict[str, Any],
    trim: dict[str, Any],
    quote: dict[str, Any] | None,
    inp: dict[str, Any],
) -> dict[str, Any]:
    prefs = inp["preferences"]
    market = inp["market"]
    tax_cfg = market.get("tax", {})
    fees_cfg = market.get("fees", {})
    fuel_cfg = market.get("fuel", {})
    neg_cfg = market.get("negotiation", {})
    fin_cfg = prefs.get("financing", {})
    buyer = prefs.get("buyer", {})
    scope = prefs.get("scope", {})

    tax_rate = float(tax_cfg.get("sales_tax_rate", 0.0)) + float(tax_cfg.get("motor_vehicle_tax_rate", 0.0))
    trade_credit = float(fin_cfg.get("trade_in_credit_usd", 0.0)) if tax_cfg.get("trade_in_tax_credit", True) else 0.0
    tax_reb_before = bool(tax_cfg.get("tax_rebates_before_tax", False))
    reg_fees = float(fees_cfg.get("registration_first_year_usd", 0.0))

    msrp, asking, rebates, addons, doc_fee, price_warnings = _resolve_pricing(listing, trim, quote, fees_cfg)

    otd_ask = compute_otd(asking, rebates, addons, doc_fee, tax_rate, reg_fees, trade_credit, tax_reb_before)
    if quote and quote.get("quoted_otd_usd"):
        asking_otd_usd = float(quote["quoted_otd_usd"])
    else:
        asking_otd_usd = otd_ask.otd_usd

    travel_cost = compute_travel_cost(
        float(listing.get("distance_miles", 0.0)),
        float(listing.get("drive_hours", 0.0)),
        float(buyer.get("travel_cost_per_mile", 0.35)),
        float(buyer.get("value_of_time_usd_hr", 40.0)),
    )
    is_used = str(listing.get("condition", "new")).lower() == "used"
    base_disc = float(neg_cfg.get("target_discount_used_pct" if is_used else "target_discount_new_pct", 0.04))
    dom_bonus = float(neg_cfg.get("high_days_on_market_bonus_pct", 0.015))
    neg = compute_negotiation_targets(
        msrp,
        asking,
        addons,
        int(listing.get("days_on_market", 14)),
        base_disc,
        dom_bonus,
        travel_cost,
        is_used=is_used,
    )
    otd_target = compute_otd(
        neg["target_selling_price_usd"], rebates, 0.0, doc_fee, tax_rate, reg_fees, trade_credit, tax_reb_before
    )

    fin = compare_financing(
        asking_otd_usd,
        float(fin_cfg.get("down_payment_usd", 5000.0)),
        float(fin_cfg.get("apr_credit_union", 0.06)),
        int(fin_cfg.get("term_months", 60)),
        promo_apr=trim.get("promo_apr"),
        promo_term_months=trim.get("promo_term_months"),
        promo_forfeits_rebate_usd=float(trim.get("promo_forfeits_rebate_usd", 0.0)),
    )
    mode = str(fin_cfg.get("mode", "compare")).lower()
    fin_interest = 0.0 if mode == "cash" else float(fin["best_finance_interest_usd"])

    fuel_key = f"{trim.get('fuel_type', 'regular')}_usd_gal"
    fuel_price = float(fuel_cfg.get(fuel_key, fuel_cfg.get("regular_usd_gal", 4.0)))
    extra_annual = float(fees_cfg.get("hybrid_or_ev_annual_fee_usd", 0.0))
    tco = estimate_tco(
        asking_otd_usd,
        fin_interest,
        float(trim.get("mpg_combined", 35.0)),
        float(scope.get("annual_miles", 12000.0)),
        fuel_price,
        extra_annual,
        float(scope.get("horizon_years", 5.0)),
        residual_fraction=float(trim.get("residual_5yr_frac", 0.55)),
        msrp_or_base_usd=msrp,
    )

    preferred = set(prefs.get("features", {}).get("preferred", []))
    trim_feats = set(trim.get("features", [])) | set(listing.get("extra_features", []))
    pref_ratio = (len(preferred & trim_feats) / len(preferred)) if preferred else 1.0

    return {
        "listing_id": listing["id"],
        "trim_id": trim["id"],
        "label": f"{listing.get('year', trim.get('year'))} {trim['make']} {trim['model']} {trim['trim']}",
        "condition": listing.get("condition", "new"),
        "year": int(listing.get("year", trim.get("year", 0))),
        "mileage": int(listing.get("mileage", 0)),
        "vin": listing.get("vin", ""),
        "stock_number": listing.get("stock_number", ""),
        "dealer_name": listing.get("dealer_name", ""),
        "dealer_city": listing.get("dealer_city", ""),
        "dealer_state": listing.get("dealer_state", ""),
        "dealer_email": listing.get("dealer_email", ""),
        "dealer_contact_url": listing.get("dealer_contact_url", ""),
        "distance_miles": float(listing.get("distance_miles", 0.0)),
        "drive_hours": float(listing.get("drive_hours", 0.0)),
        "exterior_color": listing.get("exterior_color", ""),
        "interior_color": listing.get("interior_color", ""),
        "days_on_market": int(listing.get("days_on_market", 0)),
        "url": listing.get("url", ""),
        "url_status": int(listing.get("url_status", 0)),
        "has_real_quote": quote is not None,
        "msrp_usd": round(msrp, 2),
        "asking_price_usd": round(asking, 2),
        "rebates_usd": round(rebates, 2),
        "price_warnings": price_warnings,
        "addons_usd": round(addons, 2),
        "doc_fee_usd": round(doc_fee, 2),
        "asking_otd_usd": round(asking_otd_usd, 2),
        "target_otd_usd": round(otd_target.otd_usd, 2),
        "effective_otd_plus_travel_usd": round(asking_otd_usd + travel_cost, 2),
        "mpg_city": float(trim.get("mpg_city", 0.0)),
        "mpg_highway": float(trim.get("mpg_highway", 0.0)),
        "mpg_combined": float(trim.get("mpg_combined", 0.0)),
        "cargo_behind_2nd_cuft": float(trim.get("cargo_behind_2nd_cuft", 0.0)),
        "cargo_max_cuft": float(trim.get("cargo_max_cuft", 0.0)),
        "interior_score": float(trim.get("interior_score", 7.0)),
        "reliability_score": float(trim.get("reliability_score", 7.0)),
        "preferred_feature_match": round(pref_ratio, 3),
        "matched_preferred_features": sorted(preferred & trim_feats),
        "missing_preferred_features": sorted(preferred - trim_feats),
        "financing": fin,
        "tco": tco,
        "negotiation": neg,
    }


def _norm_lower_better(values: list[float], target_value: float) -> float:
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return 1.0
    return (hi - target_value) / (hi - lo)


def _norm_higher_better(values: list[float], target_value: float) -> float:
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return 1.0
    return (target_value - lo) / (hi - lo)


def _apply_composite_scores(kept: list[dict[str, Any]], prefs: dict[str, Any]) -> None:
    if not kept:
        return
    weights = prefs.get("weights", {})
    tco_vals = [cand["tco"]["net_tco_usd"] + cand["negotiation"]["roundtrip_travel_cost_usd"] for cand in kept]
    otd_vals = [cand["effective_otd_plus_travel_usd"] for cand in kept]
    mpg_vals = [cand["mpg_combined"] for cand in kept]
    int_vals = [cand["interior_score"] for cand in kept]
    cargo_vals = [cand["cargo_behind_2nd_cuft"] for cand in kept]
    feat_vals = [cand["preferred_feature_match"] for cand in kept]
    dist_vals = [cand["drive_hours"] for cand in kept]

    for cand in kept:
        net_cost = cand["tco"]["net_tco_usd"] + cand["negotiation"]["roundtrip_travel_cost_usd"]
        score = (
            float(weights.get("tco", 0.25)) * _norm_lower_better(tco_vals, net_cost)
            + float(weights.get("otd", 0.25)) * _norm_lower_better(otd_vals, cand["effective_otd_plus_travel_usd"])
            + float(weights.get("mpg", 0.20)) * _norm_higher_better(mpg_vals, cand["mpg_combined"])
            + float(weights.get("interior_quality", 0.10)) * _norm_higher_better(int_vals, cand["interior_score"])
            + float(weights.get("cargo_space", 0.08)) * _norm_higher_better(cargo_vals, cand["cargo_behind_2nd_cuft"])
            + float(weights.get("features", 0.07)) * _norm_higher_better(feat_vals, cand["preferred_feature_match"])
            + float(weights.get("distance_convenience", 0.05)) * _norm_lower_better(dist_vals, cand["drive_hours"])
        )
        cand["composite_score"] = round(score * 100.0, 2)

    kept.sort(key=lambda item: (-item["composite_score"], item["effective_otd_plus_travel_usd"]))
    for idx, item in enumerate(kept, start=1):
        item["rank"] = idx


def _build_coverage_summary(
    inp: dict[str, Any],
    kept: list[dict[str, Any]],
    pruned: list[dict[str, Any]],
) -> dict[str, Any]:
    """Summarize total dealers visited, radius covered, and vehicles scanned vs discarded."""
    prefs = inp.get("preferences", {})
    buyer = prefs.get("buyer", {})
    search_log = inp.get("search_log", {}) or {}
    summary_cfg = search_log.get("summary", {}) if isinstance(search_log, dict) else {}
    logged_dealers = search_log.get("dealers", []) if isinstance(search_log, dict) else []

    by_dealer_counts: dict[str, dict[str, int]] = {}
    for item in kept:
        name = str(item.get("dealer_name", "Unknown Dealer")).strip()
        row = by_dealer_counts.setdefault(name, {"kept": 0, "pruned": 0})
        row["kept"] += 1
    for item in pruned:
        name = str(item.get("dealer_name", "Unknown Dealer")).strip()
        row = by_dealer_counts.setdefault(name, {"kept": 0, "pruned": 0})
        row["pruned"] += 1

    dealer_rows: list[dict[str, Any]] = []
    if logged_dealers:
        for entry in logged_dealers:
            dname = str(entry.get("dealer_name", "")).strip()
            counts = by_dealer_counts.get(dname, {"kept": 0, "pruned": 0})
            scanned = max(
                int(entry.get("vehicles_scanned", 0)),
                counts["kept"] + counts["pruned"],
            )
            matched = int(entry.get("vehicles_matching", counts["kept"] + counts["pruned"]))
            discarded = max(0, scanned - counts["kept"])
            dealer_rows.append(
                {
                    "dealer_name": dname,
                    "brand": str(entry.get("brand", "")),
                    "city": str(entry.get("city", "")),
                    "state": str(entry.get("state", "")),
                    "distance_miles": float(entry.get("distance_miles", 0.0)),
                    "drive_hours": float(entry.get("drive_hours", 0.0)),
                    "inventory_url": str(entry.get("inventory_url", "")),
                    "vehicles_scanned": scanned,
                    "vehicles_matching": matched,
                    "vehicles_kept": counts["kept"],
                    "vehicles_discarded": discarded,
                    "discard_reasons": str(entry.get("discard_reasons", "")),
                    "contact_method": str(entry.get("contact_method", "")),
                    "notes": str(entry.get("notes", "")),
                }
            )
    else:
        seen: dict[str, dict[str, Any]] = {}
        for item in [*kept, *pruned]:
            dname = str(item.get("dealer_name", "Unknown Dealer")).strip()
            if dname not in seen:
                counts = by_dealer_counts.get(dname, {"kept": 0, "pruned": 0})
                seen[dname] = {
                    "dealer_name": dname,
                    "brand": "",
                    "city": str(item.get("dealer_city", "")),
                    "state": str(item.get("dealer_state", "")),
                    "distance_miles": float(item.get("distance_miles", 0.0)),
                    "drive_hours": float(item.get("drive_hours", 0.0)),
                    "inventory_url": str(item.get("dealer_contact_url", "") or item.get("url", "")),
                    "vehicles_scanned": counts["kept"] + counts["pruned"],
                    "vehicles_matching": counts["kept"] + counts["pruned"],
                    "vehicles_kept": counts["kept"],
                    "vehicles_discarded": counts["pruned"],
                    "discard_reasons": "",
                    "contact_method": "",
                    "notes": "",
                }
        dealer_rows = list(seen.values())

    total_scanned = max(sum(int(r["vehicles_scanned"]) for r in dealer_rows), len(kept) + len(pruned))
    reason_counts: dict[str, int] = {}
    for p_item in pruned:
        for reason in p_item.get("reasons", []):
            key = str(reason).split(":", 1)[0]
            reason_counts[key] = reason_counts.get(key, 0) + 1

    return {
        "radius_miles": float(summary_cfg.get("radius_miles", buyer.get("max_drive_miles", 0.0))),
        "radius_hours": float(summary_cfg.get("radius_hours", buyer.get("max_drive_hours", 0.0))),
        "region_covered": str(summary_cfg.get("region_covered", "")),
        "last_checked": str(summary_cfg.get("last_checked", "")),
        "dealers_checked": len(dealer_rows),
        "total_vehicles_scanned": total_scanned,
        "matching_listed": len(kept) + len(pruned),
        "eligible_kept": len(kept),
        "discarded_total": max(0, total_scanned - len(kept)),
        "pruned_reasons": reason_counts,
        "dealer_rows": dealer_rows,
    }


def score_listings(inp: dict[str, Any], require_verified_urls: bool = False) -> dict[str, Any]:
    """Prune ineligible listings and rank surviving candidates."""
    trims = _trim_map(inp.get("trims", []))
    quotes = latest_quotes(inp.get("quotes", []))
    prefs = inp["preferences"]

    kept: list[dict[str, Any]] = []
    pruned: list[dict[str, Any]] = []

    for listing in inp.get("listings", []):
        trim = trims.get(str(listing.get("trim_id", "")))
        quote = quotes.get(str(listing.get("id", "")))
        if quote and (quote_conditions(quote) or (quote.get("quoted_otd_usd") is not None and quote_breakdown_gaps(quote))
                      or quote.get("vin") and str(quote["vin"]).upper() != str(listing.get("vin") or "").upper()):
            quote = None
        if trim is None:
            pruned.append(
                {
                    "listing_id": listing.get("id", "unknown"),
                    "label": str(listing.get("trim_id", "unknown")),
                    "url": listing.get("url", ""),
                    "reasons": [f"unknown_trim:{listing.get('trim_id', 'missing')}"],
                }
            )
            continue

        evaluated = _evaluate_one(listing, trim, quote, inp)
        reasons = _check_constraints(listing, trim, prefs, evaluated["asking_otd_usd"], require_verified_urls)
        if reasons:
            pruned.append(
                {
                    "listing_id": evaluated["listing_id"],
                    "label": evaluated["label"],
                    "dealer_name": evaluated["dealer_name"],
                    "asking_otd_usd": evaluated["asking_otd_usd"],
                    "url": evaluated["url"],
                    "reasons": reasons,
                }
            )
        else:
            kept.append(evaluated)

    _apply_composite_scores(kept, prefs)
    return {
        "profile_name": inp.get("profile_name", "profile"),
        "case": inp.get("case", "v"),
        "kept_count": len(kept),
        "pruned_count": len(pruned),
        "kept": kept,
        "pruned": pruned,
        "coverage": _build_coverage_summary(inp, kept, pruned),
    }
