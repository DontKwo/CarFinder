"""One-at-a-time sensitivity analysis for car rankings."""

import copy
from typing import Any

from carkit.inputs import CASES, resolved_inputs
from carkit.model import score_listings


def _winner_id(res: dict[str, Any]) -> str:
    kept = res.get("kept", [])
    return str(kept[0]["listing_id"]) if kept else "NONE"


def run_sensitivity(raw_inputs: dict[str, Any], require_verified_urls: bool = False) -> list[dict[str, Any]]:
    """Test how the #1 ranked car shifts across uncertain ranges and buyer assumptions."""
    base_inp = resolved_inputs(raw_inputs, "v")
    base_res = score_listings(base_inp, require_verified_urls=require_verified_urls)
    base_winner = _winner_id(base_res)
    checks: list[dict[str, Any]] = []

    for case in CASES:
        if case == "v":
            continue
        res = score_listings(resolved_inputs(raw_inputs, case), require_verified_urls=require_verified_urls)
        checks.append(
            {
                "scenario": f"uncertainty_case_{case}",
                "winner_id": _winner_id(res),
                "changed_from_base": _winner_id(res) != base_winner,
                "winner_otd_usd": res["kept"][0]["asking_otd_usd"] if res["kept"] else None,
            }
        )

    sweeps = [
        ("fuel_price_plus_30pct", lambda data: _scale_fuel(data, 1.30)),
        ("fuel_price_minus_25pct", lambda data: _scale_fuel(data, 0.75)),
        ("annual_miles_18000", lambda data: _set_scope(data, "annual_miles", 18000)),
        ("annual_miles_7000", lambda data: _set_scope(data, "annual_miles", 7000)),
        ("horizon_8_years", lambda data: _set_scope(data, "horizon_years", 8)),
        ("cash_buyer_mode", lambda data: _set_fin(data, "mode", "cash")),
    ]
    for name, mutator in sweeps:
        variant = copy.deepcopy(base_inp)
        mutator(variant)
        res = score_listings(variant, require_verified_urls=require_verified_urls)
        checks.append(
            {
                "scenario": name,
                "winner_id": _winner_id(res),
                "changed_from_base": _winner_id(res) != base_winner,
                "winner_otd_usd": res["kept"][0]["asking_otd_usd"] if res["kept"] else None,
            }
        )
    return checks


def _scale_fuel(inp: dict[str, Any], factor: float) -> None:
    fuel = inp["market"].get("fuel", {})
    for key, fuel_price in list(fuel.items()):
        if isinstance(fuel_price, (int, float)):
            fuel[key] = fuel_price * factor


def _set_scope(inp: dict[str, Any], key: str, value: float) -> None:
    inp["preferences"].setdefault("scope", {})[key] = value


def _set_fin(inp: dict[str, Any], key: str, value: Any) -> None:
    inp["preferences"].setdefault("financing", {})[key] = value
