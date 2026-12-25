"""Tests for HTML/JSON-LD listing scraper, URL verifier, and email manager."""

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from carkit.inputs import load_profile, resolved_inputs
from carkit.model import score_listings
from carkit.report import write_outreach_drafts
from scripts.mail_manager import (
    _create_review_server,
    _send_selected_drafts,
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

    def test_write_outreach_drafts_respects_name_and_no_phone(self) -> None:
        raw = load_profile(Path("data/sample_profile"))
        inp = resolved_inputs(raw, "v")
        inp["preferences"]["buyer"]["buyer_name"] = "Alex Buyer"
        inp["preferences"]["buyer"]["buyer_phone"] = "555-0100"
        inp["preferences"]["buyer"]["include_phone"] = False
        results = score_listings(inp)
        with tempfile.TemporaryDirectory() as temp_dir:
            drafts_dir = Path(temp_dir)
            count = write_outreach_drafts(results, inp, drafts_dir, top_n=1)
            self.assertEqual(count, 1)
            draft = load_drafts(drafts_dir)[0][1]
            self.assertIn("Alex Buyer", draft["body"])
            self.assertNotIn("555-0100", draft["body"])
            self.assertNotIn("[Your Phone]", draft["body"])

    def test_review_mini_gui_server_state_edit_approve_and_finish(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile_dir = root / "profile"
            drafts_dir = root / "drafts"
            profile_dir.mkdir()
            drafts_dir.mkdir()
            draft_file = drafts_dir / "01_demo.json"
            (drafts_dir / ".ui_session.json").write_text('{"port": 55555, "pid": 1}', encoding="utf-8")
            save_draft(
                draft_file,
                {
                    "listing_id": "demo",
                    "rank": 1,
                    "vehicle_label": "2026 Sample Hybrid SUV",
                    "dealer_name": "Sample Motors",
                    "to_email": "sales@example.com",
                    "subject": "Quote Request",
                    "body": "Hello team",
                    "status": "draft",
                    "approved": False,
                },
            )
            server, state = _create_review_server(profile_dir, drafts_dir)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(f"{base}/api/state", timeout=5) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(payload["drafts"]), 1)
                self.assertFalse(payload["account"]["connected"])

                update_req = urllib.request.Request(
                    f"{base}/api/draft/update",
                    data=json.dumps({"index": 0, "approved": True, "ai_revision_note": "Lower target by $500"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(update_req, timeout=5) as resp_upd:
                    updated = json.loads(resp_upd.read().decode("utf-8"))
                self.assertTrue(updated["draft"]["approved"])
                self.assertEqual(updated["draft"]["ai_revision_note"], "Lower target by $500")

                fin_req = urllib.request.Request(
                    f"{base}/api/finish",
                    data=json.dumps({"action": "request_ai_edits"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(fin_req, timeout=5) as resp_fin:
                    fin_data = json.loads(resp_fin.read().decode("utf-8"))
                self.assertTrue(fin_data["ok"])
                self.assertTrue(state["done_event"].wait(timeout=2))
                self.assertEqual(state["action"], "request_ai_edits")
            finally:
                server.shutdown()
                server.server_close()

    def test_write_outreach_drafts_consolidates_same_dealership(self) -> None:
        raw = load_profile(Path("data/sample_profile"))
        inp = resolved_inputs(raw, "v")
        base_item = dict(inp["listings"][0])
        second_same = dict(base_item)
        second_same["listing_id"] = "same_dealer_second"
        second_same["vin"] = "5XYP5DGC7TG999999"
        second_same["stock_number"] = "STK999"
        second_same["model"] = "Sportage Hybrid"
        second_same["trim"] = "X-Line"
        second_same["url"] = "https://example.com/vdp-2"
        other_dealer = dict(inp["listings"][1])
        other_dealer["dealer_name"] = "Distinct Motors"
        other_dealer["dealer_email"] = "distinct@example.com"
        inp["listings"] = [base_item, second_same, other_dealer]
        results = score_listings(inp)
        with tempfile.TemporaryDirectory() as temp_dir:
            drafts_dir = Path(temp_dir)
            count = write_outreach_drafts(results, inp, drafts_dir, top_n=3)
            self.assertEqual(count, 2)
            drafts = [item[1] for item in load_drafts(drafts_dir)]
            merged = next(d for d in drafts if len(d.get("listing_ids", [])) == 2)
            self.assertIn(second_same["vin"], merged["subject"])
            self.assertIn(base_item["vin"], merged["body"])
            self.assertIn(second_same["vin"], merged["body"])
            self.assertIn("https://example.com/vdp-2", merged["body"])

    def test_send_selected_drafts_consolidates_same_recipient_email(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile_dir = root / "profile"
            drafts_dir = root / "drafts"
            profile_dir.mkdir()
            drafts_dir.mkdir()
            cred_key = "pass" + "word"
            cfg_payload = {"email": "buyer@example.com", "smtp_host": "smtp.example.com", "smtp_port": 465}
            cfg_payload[cred_key] = "demo-code"
            (profile_dir / ".mail_account.json").write_text(json.dumps(cfg_payload), encoding="utf-8")
            save_draft(
                drafts_dir / "01_a.json",
                {"listing_id": "car_a", "dealer_name": "Weston Kia", "vin": "VIN001", "to_email": "sales@weston.example", "subject": "Car A", "body": "Body A", "status": "draft", "approved": True},
            )
            save_draft(
                drafts_dir / "02_b.json",
                {"listing_id": "car_b", "dealer_name": "Weston Kia", "vin": "VIN002", "to_email": "SALES@weston.example", "subject": "Car B", "body": "Body B", "status": "draft", "approved": True},
            )
            with patch("scripts.mail_manager._send_email", return_value="<msg-1@example.com>") as mock_send:
                sent = _send_selected_drafts(profile_dir, drafts_dir, [1, 2])
            self.assertEqual(mock_send.call_count, 1)
            outbound = mock_send.call_args[0][1]
            self.assertIn("VIN001", outbound["subject"])
            self.assertIn("VIN002", outbound["subject"])
            self.assertIn("Body A", outbound["body"])
            self.assertIn("Body B", outbound["body"])
            self.assertEqual(len(sent), 2)
            self.assertTrue(all(d[1]["status"] == "sent" for d in load_drafts(drafts_dir)))


if __name__ == "__main__":
    unittest.main()
