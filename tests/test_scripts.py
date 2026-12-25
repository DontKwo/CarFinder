"""Tests for HTML/JSON-LD listing scraper, URL verifier, and email manager."""

import tempfile
import unittest
from pathlib import Path

from scripts.mail_manager import (
    append_quote_toml,
    infer_provider,
    load_drafts,
    parse_dealer_reply,
    save_draft,
)
from scripts.scrape_listing import extract_listing_fields
from scripts.send_outreach import load_drafts as load_legacy_drafts
from scripts.verify_links import is_soft_dead

SAMPLE_HTML = """<!doctype html>
<html>
<head>
  <title>2026 Sample Horizon Hybrid Touring AWD - Denver Auto</title>
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "Vehicle",
    "name": "2026 Sample Horizon Hybrid Touring AWD",
    "vehicleIdentificationNumber": "5XYP5DGC7TG000001",
    "mileageFromOdometer": {"@type": "QuantitativeValue", "value": "12"},
    "offers": {
      "@type": "Offer",
      "price": "40450",
      "seller": {"@type": "Organization", "name": "Denver Sample Auto"}
    }
  }
  </script>
</head>
<body><h1>Listing</h1></body>
</html>
"""


class ScriptTests(unittest.TestCase):
    def test_extract_listing_fields_parses_json_ld(self) -> None:
        parsed = extract_listing_fields(SAMPLE_HTML, "https://example.com/vdp", 200)
        self.assertEqual(parsed["vin"], "5XYP5DGC7TG000001")
        self.assertEqual(parsed["price_usd"], 40450.0)
        self.assertEqual(parsed["mileage"], 12)
        self.assertEqual(parsed["dealer_name"], "Denver Sample Auto")

    def test_load_drafts_reads_sorted_json(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            draft_path = Path(temp_dir) / "01_test.json"
            draft_path.write_text('{"listing_id":"a","subject":"S","body":"B","to_email":""}', encoding="utf-8")
            self.assertEqual(len(load_legacy_drafts(Path(temp_dir))), 1)
            self.assertEqual(len(load_drafts(Path(temp_dir))), 1)

    def test_is_soft_dead_detects_sold_pages(self) -> None:
        self.assertTrue(is_soft_dead("<html>Sorry, this vehicle has been sold.</html>"))
        self.assertFalse(is_soft_dead("<html>2026 Sample Horizon Hybrid available now</html>"))

    def test_mail_manager_provider_reply_parser_and_save_draft(self) -> None:
        self.assertEqual(infer_provider("sample@" + "gmail.com"), "gmail")
        self.assertEqual(infer_provider("sample@" + "outlook.com"), "outlook")
        reply = (
            "Thanks for reaching out on VIN 1SAMPLE0000000001. "
            "Our selling price is $40,100 with doc fee $200, add-ons $0, and total out-the-door price is $44,731.50."
        )
        parsed = parse_dealer_reply(reply)
        self.assertEqual(parsed["vin"], "1SAMPLE0000000001")
        self.assertEqual(parsed["quoted_selling_price_usd"], 40100.0)
        self.assertEqual(parsed["quoted_otd_usd"], 44731.5)
        self.assertEqual(parsed["doc_fee_usd"], 200.0)
        self.assertEqual(parsed["addons_usd"], 0.0)

        with tempfile.TemporaryDirectory() as temp_dir:
            profile_dir = Path(temp_dir)
            draft_json = profile_dir / "01_car.json"
            save_draft(draft_json, {"listing_id": "car1", "to_email": "sales@example.com", "subject": "Hi", "body": "Body"})
            self.assertTrue(draft_json.with_suffix(".eml").exists())
            quotes_file = append_quote_toml(profile_dir, {"listing_id": "car1", "quoted_otd_usd": 44731.5})
            self.assertIn("quoted_otd_usd = 44731.5", quotes_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
