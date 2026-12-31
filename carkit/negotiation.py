"""Quote comparison, negotiation scenarios, and distance-vs-price tradeoffs."""

from datetime import UTC, datetime
from math import isfinite
from typing import Any

QUOTE_LINES = (
    ("quoted_selling_price_usd", "selling price"),
    ("rebates_included_usd", "rebates"),
    ("addons_usd", "add-ons"),
    ("doc_fee_usd", "doc fee"),
    ("other_fees_usd", "other fees"),
    ("sales_tax_usd", "sales tax"),
    ("reg_fees_usd", "registration/title"),
)


def _money(value: Any) -> bool:
    return type(value) in (int, float) and isfinite(value) and value >= 0


def latest_quotes(quotes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(quote["listing_id"]): quote for quote in quotes if quote.get("listing_id")}


def quote_breakdown_gaps(quote: dict[str, Any]) -> list[str]:
    total = quote.get("quoted_otd_usd")
    gaps = [label for key, label in QUOTE_LINES if not _money(quote.get(key))]
    if not _money(total) or total <= 0:
        return ["out-the-door total", *gaps]
    if not gaps:
        calculated = sum(quote[key] for key, _ in QUOTE_LINES if key != "rebates_included_usd") - quote["rebates_included_usd"]
        if round(calculated, 2) != round(total, 2):
            return ["line items do not add to the quoted total"]
    return gaps


def quote_conditions(quote: dict[str, Any]) -> list[str]:
    flags = [label for key, label in (("review_required", "review required"), ("conditional", "conditional offer"),
                                     ("financing_required", "financing required"), ("estimated", "estimate")) if quote.get(key)]
    expiry = quote.get("valid_until")
    if expiry:
        try:
            if datetime.fromisoformat(str(expiry)).date() < datetime.now(UTC).date():
                flags.append("expired")
        except ValueError:
            flags.append("unverified expiry")
    return flags


def comparable_quote(quote: dict[str, Any], listing: dict[str, Any]) -> bool:
    return bool(listing.get("trim_id") and listing.get("year") and listing.get("dealer_name") and listing.get("vin")
                and listing.get("url_status") == 200 and not listing.get("sold") and listing.get("condition", "new") == "new"
                and not quote_conditions(quote) and not quote_breakdown_gaps(quote)
                and quote.get("addons_usd") == 0 and quote.get("rebates_included_usd") == 0
                and (not quote.get("vin") or str(quote["vin"]).upper() == str(listing["vin"]).upper()))


def quote_standings(quotes: dict[str, dict[str, Any]], listings: dict[str, dict[str, Any]]) -> dict[tuple[int, str], list[str]]:
    by_trim: dict[tuple[int, str], list[str]] = {}
    seen_stores: set[tuple[int, str, str]] = set()
    seen_vins: set[str] = set()
    eligible_ids = [lid for lid, quote in quotes.items() if comparable_quote(quote, listings.get(lid, {}))]
    for lid in sorted(eligible_ids, key=lambda key: quotes[key]["quoted_otd_usd"]):
        row = listings[lid]
        trim_key = (row["year"], row["trim_id"])
        store_key = (*trim_key, " ".join(row["dealer_name"].casefold().split()))
        vin = row["vin"].strip().upper()
        if vin not in seen_vins and store_key not in seen_stores:
            by_trim.setdefault(trim_key, []).append(lid)
            seen_vins.add(vin)
            seen_stores.add(store_key)
    return by_trim


def compute_travel_cost(
    distance_miles: float,
    drive_hours: float,
    cost_per_mile: float,
    value_of_time_usd_hr: float,
) -> float:
    """Estimate round-trip vehicle + buyer time cost for picking up a car."""
    roundtrip_miles = max(0.0, distance_miles) * 2.0
    roundtrip_hours = max(0.0, drive_hours) * 2.0
    return round(roundtrip_miles * cost_per_mile + roundtrip_hours * value_of_time_usd_hr, 2)


def _round_market_step(value: float, step: float = 500.0) -> float:
    """Round negotiation figures cleanly to the nearest market increment so offers look natural."""
    if value <= 0.0:
        return 0.0
    return float(round(value / step) * step)


def compute_negotiation_targets(
    msrp_usd: float,
    asking_price_usd: float,
    addons_usd: float,
    days_on_market: int,
    base_discount_pct: float,
    dom_bonus_pct: float,
    travel_cost_usd: float,
    is_used: bool = False,
) -> dict[str, float]:
    """Derive fair rounded target offer, counter opener, walk-away price, and leverage score."""
    anchor = asking_price_usd if is_used or msrp_usd <= 0.0 else msrp_usd
    dom_factor = 1.0 if days_on_market >= 45 else (0.5 if days_on_market >= 21 else 0.0)
    target_pct = max(0.0, base_discount_pct + dom_factor * dom_bonus_pct)
    aggressive_pct = target_pct + 0.02

    raw_target = min(asking_price_usd, anchor * (1.0 - target_pct))
    target_price = min(asking_price_usd, _round_market_step(raw_target, 500.0))
    raw_aggressive = min(target_price, anchor * (1.0 - aggressive_pct))
    aggressive_price = min(target_price, _round_market_step(raw_aggressive, 500.0))
    walk_away_price = min(asking_price_usd, _round_market_step(asking_price_usd - max(0.0, addons_usd) * 0.5, 500.0))
    savings_vs_ask = max(0.0, (asking_price_usd + addons_usd) - target_price)
    leverage_score = min(10.0, round((target_pct * 100.0) + (2.0 if addons_usd > 0 else 0.0), 2))
    return {
        "target_selling_price_usd": round(target_price, 2),
        "aggressive_offer_usd": round(aggressive_price, 2),
        "walk_away_selling_price_usd": round(walk_away_price, 2),
        "expected_negotiation_savings_usd": round(savings_vs_ask, 2),
        "roundtrip_travel_cost_usd": round(travel_cost_usd, 2),
        "leverage_score": leverage_score,
    }
