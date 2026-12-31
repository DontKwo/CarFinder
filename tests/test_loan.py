"""Tests for OTD calculation and financing comparison math."""

import unittest

from carkit.loan import compare_financing, compute_otd, monthly_payment


class LoanTests(unittest.TestCase):
    def test_zero_apr_monthly_payment(self) -> None:
        self.assertAlmostEqual(monthly_payment(36000.0, 0.0, 60), 600.0, places=2)

    def test_otd_rebate_taxable_vs_nontaxable(self) -> None:
        after_tax = compute_otd(40000.0, 1000.0, 0.0, 200.0, 0.10, 500.0, tax_rebates_before_tax=False)
        before_tax = compute_otd(40000.0, 1000.0, 0.0, 200.0, 0.10, 500.0, tax_rebates_before_tax=True)
        self.assertAlmostEqual(after_tax.sales_tax_usd, 4020.0, places=2)
        self.assertAlmostEqual(before_tax.sales_tax_usd, 3920.0, places=2)
        self.assertAlmostEqual(after_tax.otd_usd - before_tax.otd_usd, 100.0, places=2)

    def test_promo_apr_beats_credit_union_when_gap_large(self) -> None:
        cmp = compare_financing(
            otd_usd=42000.0,
            down_payment_usd=6000.0,
            cu_apr=0.065,
            term_months=60,
            promo_apr=0.019,
            promo_term_months=60,
            promo_forfeits_rebate_usd=1000.0,
        )
        self.assertEqual(cmp["best_finance_option"], "oem_promo")


if __name__ == "__main__":
    unittest.main()
