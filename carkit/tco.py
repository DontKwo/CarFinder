"""Total Cost of Ownership (TCO) fuel, fee, and depreciation math."""


def annual_fuel_cost(mpg_combined: float, annual_miles: float, fuel_price_usd: float) -> float:
    """Calculate yearly fuel spend from EPA combined MPG and local gas price."""
    if mpg_combined <= 0.0:
        raise ValueError("mpg_combined must be positive")
    return (max(0.0, annual_miles) / mpg_combined) * max(0.0, fuel_price_usd)


def estimate_tco(
    otd_usd: float,
    finance_interest_usd: float,
    mpg_combined: float,
    annual_miles: float,
    fuel_price_usd: float,
    annual_extra_fees_usd: float,
    horizon_years: float,
    residual_fraction: float = 0.55,
    msrp_or_base_usd: float | None = None,
) -> dict[str, float]:
    """Estimate multi-year ownership cost net of expected residual value."""
    yr_fuel = annual_fuel_cost(mpg_combined, annual_miles, fuel_price_usd)
    total_fuel = yr_fuel * horizon_years
    total_extra_fees = max(0.0, annual_extra_fees_usd) * horizon_years
    base_resale = msrp_or_base_usd if msrp_or_base_usd is not None else otd_usd * 0.90
    resale_usd = max(0.0, base_resale * max(0.0, min(1.0, residual_fraction)))
    gross_cash_out = otd_usd + finance_interest_usd + total_fuel + total_extra_fees
    net_tco = gross_cash_out - resale_usd
    return {
        "annual_fuel_usd": round(yr_fuel, 2),
        "horizon_fuel_usd": round(total_fuel, 2),
        "horizon_extra_fees_usd": round(total_extra_fees, 2),
        "estimated_resale_usd": round(resale_usd, 2),
        "gross_cash_out_usd": round(gross_cash_out, 2),
        "net_tco_usd": round(net_tco, 2),
    }
