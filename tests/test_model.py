"""Tests for pruning, scoring, sensitivity, and end-to-end report generation."""

import tempfile
import unittest
from pathlib import Path

from carkit.__main__ import main as cli_main
from carkit.inputs import load_profile, resolved_inputs
from carkit.model import score_listings


class ModelTests(unittest.TestCase):
    def test_sample_profile_pruning_and_ranking(self) -> None:
        raw = load_profile(Path("data/sample_profile"))
        res = score_listings(resolved_inputs(raw, "v"), require_verified_urls=True)
        self.assertEqual(res["kept_count"], 2)
        self.assertEqual(res["pruned_count"], 1)
        self.assertEqual(res["pruned"][0]["listing_id"], "sample_pruned_no_360")
        self.assertIn("missing_feature:360_camera", res["pruned"][0]["reasons"])

    def test_quote_override_changes_otd(self) -> None:
        raw = load_profile(Path("data/sample_profile"))
        raw["quotes"] = [
            {
                "listing_id": "sample_denver_01",
                "quoted_selling_price_usd": 38500.0,
                "rebates_included_usd": 1500.0,
                "addons_usd": 0.0,
                "doc_fee_usd": 695.0,
            }
        ]
        res = score_listings(resolved_inputs(raw, "v"), require_verified_urls=True)
        denver = next(x for x in res["kept"] if x["listing_id"] == "sample_denver_01")
        self.assertTrue(denver["has_real_quote"])
        self.assertLess(denver["asking_otd_usd"], 43000.0)

    def test_cli_generates_report_sources_and_drafts(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            out_dir = Path(temp_dir) / "out"
            rc = cli_main(["data/sample_profile", "--draft-emails", "--out", str(out_dir)])
            self.assertEqual(rc, 0)
            self.assertTrue((out_dir / "report.md").exists())
            self.assertTrue((out_dir / "results.json").exists())
            self.assertTrue((out_dir / "sources.md").exists())
            self.assertTrue((out_dir / "outreach_drafts" / "01_sample_boulder_02.txt").exists() or (out_dir / "outreach_drafts" / "01_sample_denver_01.txt").exists())


if __name__ == "__main__":
    unittest.main()
