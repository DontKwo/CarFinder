"""Out-The-Door (OTD) pricing and cash vs financing amortization math."""

from dataclasses import dataclass


def monthly_payment(principal_usd: float, apr: float, months: int) -> float:
    """Compute level monthly payment for an amortizing auto loan."""
    if months <= 0:
        raise ValueError("months must be positive")
    if principal_usd <= 0.0:
        return 0.0
    rate = apr / 12.0
    if rate == 0.0:
        return principal_usd / months
    discount = (1.0 + rate) ** -months
    return principal_usd * rate / (1.0 - discount)


@dataclass(frozen=True)
class OtdBreakdown:
    """Itemized Out-The-Door calculation."""

    selling_price_usd: float
    rebates_usd: float
    addons_usd: float
    doc_fee_usd: float
    taxable_amount_usd: float
    sales_tax_usd: float
    reg_fees_usd: float
    otd_usd: float


def compute_otd(
    selling_price_usd: float,
    rebates_usd: float,
    addons_usd: float,
    doc_fee_usd: float,
    tax_rate: float,
    reg_fees_usd: float,
    trade_in_credit_usd: float = 0.0,
    tax_rebates_before_tax: bool = False,
) -> OtdBreakdown:
    """Calculate exact Out-The-Door cost under jurisdiction tax rules."""
    vehicle_plus_addons = max(0.0, selling_price_usd + addons_usd)
    taxable_base = vehicle_plus_addons + doc_fee_usd
    if tax_rebates_before_tax:
        taxable_base -= rebates_usd
    taxable_base = max(0.0, taxable_base - max(0.0, trade_in_credit_usd))
    sales_tax = taxable_base * max(0.0, tax_rate)
    net_price = max(0.0, vehicle_plus_addons - rebates_usd)
    otd = net_price + doc_fee_usd + sales_tax + max(0.0, reg_fees_usd)
    return OtdBreakdown(
        selling_price_usd=round(selling_price_usd, 2),
        rebates_usd=round(rebates_usd, 2),
        addons_usd=round(addons_usd, 2),
        doc_fee_usd=round(doc_fee_usd, 2),
        taxable_amount_usd=round(taxable_base, 2),
        sales_tax_usd=round(sales_tax, 2),
        reg_fees_usd=round(reg_fees_usd, 2),
        otd_usd=round(otd, 2),
    )


def compare_financing(
    otd_usd: float,
    down_payment_usd: float,
    cu_apr: float,
    term_months: int,
    promo_apr: float | None = None,
    promo_term_months: int | None = None,
    promo_forfeits_rebate_usd: float = 0.0,
) -> dict[str, float | str]:
    """Compare cash, credit union financing, and OEM promo financing."""
    cu_principal = max(0.0, otd_usd - down_payment_usd)
    cu_pmt = monthly_payment(cu_principal, cu_apr, term_months)
    cu_interest = max(0.0, cu_pmt * term_months - cu_principal)
    result: dict[str, float | str] = {
        "cash_total_usd": round(otd_usd, 2),
        "cu_principal_usd": round(cu_principal, 2),
        "cu_monthly_usd": round(cu_pmt, 2),
        "cu_interest_usd": round(cu_interest, 2),
        "cu_total_paid_usd": round(otd_usd + cu_interest, 2),
    }
    if promo_apr is not None and promo_term_months:
        promo_otd = otd_usd + max(0.0, promo_forfeits_rebate_usd)
        promo_principal = max(0.0, promo_otd - down_payment_usd)
        promo_pmt = monthly_payment(promo_principal, promo_apr, promo_term_months)
        promo_interest = max(0.0, promo_pmt * promo_term_months - promo_principal)
        promo_total = promo_otd + promo_interest
        result["promo_monthly_usd"] = round(promo_pmt, 2)
        result["promo_interest_usd"] = round(promo_interest, 2)
        result["promo_total_paid_usd"] = round(promo_total, 2)
        result["best_finance_option"] = "oem_promo" if promo_total < result["cu_total_paid_usd"] else "credit_union"
        result["best_finance_interest_usd"] = round(
            min(cu_interest, promo_interest + max(0.0, promo_forfeits_rebate_usd)), 2
        )
    else:
        result["best_finance_option"] = "credit_union"
        result["best_finance_interest_usd"] = round(cu_interest, 2)
    return result
