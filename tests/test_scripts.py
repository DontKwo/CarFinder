"""Tests for HTML/JSON-LD listing scraper, URL verifier, and email manager."""

import email.message
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Self
from unittest.mock import MagicMock, patch

from carkit.inputs import load_profile, resolved_inputs
from carkit.model import score_listings
from carkit.negotiation import compute_negotiation_targets
from carkit.report import write_outreach_drafts, write_report
from scripts.form_helper import (
    _build_browser_autofill_script,
    _build_post_submit_confirm_script,
    _build_submit_button_coords_script,
    _build_submit_readiness_script,
    _verify_submission_after_click,
    compact_message_for_limit,
    parse_html_form_fields,
)
from scripts.mail_manager import (
    _create_review_server,
    _extract_plain_body,
    _send_selected_drafts,
    append_quote_toml,
    build_negotiation_state,
    compose_followup_draft,
    infer_provider,
    load_contact_profile,
    load_drafts,
    parse_dealer_reply,
    save_contact_profile,
    save_draft,
    sync_inbox_replies,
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
            self.assertIn("Best,", draft["body"])
            self.assertNotIn("555-0100", draft["body"])
            self.assertNotIn("[Your Phone]", draft["body"])
            neg = compute_negotiation_targets(42450.0, 41423.0, 0.0, 30, 0.04, 0.015, 25.0)
            self.assertEqual(neg["target_selling_price_usd"] % 500, 0)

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

    def test_parse_html_form_fields_static_and_dynamic(self) -> None:
        draft = {
            "listing_id": "d1",
            "dealer_name": "Sample Kia",
            "buyer_name": "Alex Buyer",
            "buyer_email": "alex@example.com",
            "buyer_phone": "555-0100",
            "buyer_zip": "98029",
            "body": "Requesting OTD pricing.",
        }
        contact = {
            "first_name": "Alex",
            "last_name": "Buyer",
            "email": "alex@example.com",
            "phone": "555-0100",
            "home_zip": "98029",
        }
        static_html = """<!doctype html><html><body>
        <form>
          <input type="text" name="FirstName" required>
          <input type="text" name="LastName" required>
          <input type="email" name="Email" required>
          <input type="tel" name="Phone">
          <input type="text" name="Zip">
          <textarea name="Comments"></textarea>
          <input type="text" name="fax_number">
          <input type="text" name="address_line3">
        </form>
        <div class="g-recaptcha"></div>
        </body></html>"""
        parsed = parse_html_form_fields(static_html, "https://dealer.example.com/contactus.aspx", draft, contact)
        self.assertEqual(parsed["status"], "form_detected")
        self.assertTrue(parsed["has_captcha"])
        roles = [row["role"] for row in parsed["fields"]]
        self.assertEqual(roles, ["first_name", "last_name", "email", "phone", "zip", "message"])
        values = {row["role"]: row["value"] for row in parsed["fields"]}
        self.assertEqual(values["first_name"], "Alex")
        self.assertEqual(values["zip"], "98029")
        self.assertEqual(values["message"], "Requesting OTD pricing.")

        dynamic_html = '<html><body><a href="/contactus">Contact Dealer</a></body></html>'
        dyn = parse_html_form_fields(dynamic_html, "https://dealer.example.com/vdp.htm", draft, contact)
        self.assertEqual(dyn["status"], "dynamic_form")
        self.assertEqual(dyn["form_url"], "https://dealer.example.com/contactus")
        self.assertEqual(len(dyn["fields"]), 6)

    def test_contact_profile_and_review_server_form_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile_dir = root / "profile"
            drafts_dir = root / "drafts"
            profile_dir.mkdir(parents=True)
            drafts_dir.mkdir(parents=True)
            (profile_dir / "preferences.toml").write_text(
                '[buyer]\nbuyer_name = "Initial User"\nhome_zip = "98029"\n',
                encoding="utf-8",
            )
            save_draft(
                drafts_dir / "01_dealer.json",
                {
                    "listing_id": "d1",
                    "dealer_name": "Dealer One",
                    "dealer_contact_url": "https://dealer.example.com/contact",
                    "to_email": "",
                    "subject": "OTD Request",
                    "body": "Hello,\nPlease quote VIN123.\nBest,\nInitial User\nZIP 98029\n",
                    "buyer_name": "Initial User",
                    "buyer_zip": "98029",
                    "approved": False,
                    "status": "draft",
                },
            )
            contact, updated = save_contact_profile(
                profile_dir,
                drafts_dir,
                {"first_name": "Casey", "last_name": "Park", "email": "casey@example.com", "phone": "555-0142"},
            )
            self.assertEqual(contact["first_name"], "Casey")
            loaded = load_contact_profile(profile_dir)
            self.assertEqual(loaded["last_name"], "Park")
            self.assertEqual(loaded["email"], "casey@example.com")
            self.assertEqual(loaded["home_zip"], "98029")
            self.assertIn("Casey Park", updated[0]["body"])
            self.assertIn("555-0142", updated[0]["body"])

            server, _ = _create_review_server(profile_dir, drafts_dir)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_address[1]}"
                req1 = urllib.request.Request(
                    f"{base}/api/contact/update",
                    data=json.dumps({"first_name": "Sam", "last_name": "Kim", "email": "sam@example.com", "phone": ""}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req1, timeout=5) as resp1:
                    payload1 = json.loads(resp1.read().decode("utf-8"))
                self.assertEqual(payload1["contact"]["first_name"], "Sam")
                self.assertIn("Best,\nSam Kim", payload1["drafts"][0]["body"])

                approve_req = urllib.request.Request(f"{base}/api/draft/approve-all", data=b"{}", method="POST")
                with urllib.request.urlopen(approve_req, timeout=5) as resp_app:
                    app_payload = json.loads(resp_app.read().decode("utf-8"))
                self.assertTrue(app_payload["drafts"][0]["approved"])

                sample_form = '<html><body><form><input name="Email"><textarea name="Comments"></textarea></form></body></html>'
                with patch("scripts.form_helper._fetch_html_cached", return_value=sample_form):
                    req2 = urllib.request.Request(
                        f"{base}/api/form/inspect",
                        data=json.dumps({"index": 0}).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req2, timeout=5) as resp2:
                        payload2 = json.loads(resp2.read().decode("utf-8"))
                self.assertEqual(payload2["form_preview"]["status"], "form_detected")
                roles = {f["role"]: f["value"] for f in payload2["form_preview"]["fields"]}
                self.assertEqual(roles["email"], "sam@example.com")
                self.assertIn("Sam Kim", roles["message"])

                req3 = urllib.request.Request(f"{base}/api/form/inspect-all", data=b"{}", method="POST")
                with (
                    patch("scripts.form_helper._fetch_html_cached", return_value=sample_form),
                    urllib.request.urlopen(req3, timeout=5) as resp3,
                ):
                    payload3 = json.loads(resp3.read().decode("utf-8"))
                self.assertEqual(payload3["summary"]["checked"], 1)
                self.assertIn("d1", payload3["results"])
            finally:
                server.shutdown()
                server.server_close()

    def test_form_maxlength_compaction_required_phone_and_role_disambiguation(self) -> None:
        long_body = (
            "Hello Sample Kia Internet Sales Team,\n\n"
            "I am interested in 3 vehicles in your inventory:\n\n"
            "1. 2027 Kia Sportage Hybrid SX-Prestige AWD (VIN: 111AAA111AAA11111, Stock #: K101)\n"
            "   Listing: https://www.example.com/viewdetails/new/111aaa111aaa11111/2027-kia-sportage-hybrid\n"
            "2. 2027 Kia Sportage Hybrid SX-Prestige AWD (VIN: 222BBB222BBB22222, Stock #: K102)\n"
            "   Listing: https://www.example.com/viewdetails/new/222bbb222bbb22222/2027-kia-sportage-hybrid\n"
            "3. 2027 Kia Sportage Hybrid SX-Prestige AWD (VIN: 333CCC333CCC33333, Stock #: K103)\n"
            "   Listing: https://www.example.com/viewdetails/new/333ccc333ccc33333/2027-kia-sportage-hybrid\n\n"
            "For each vehicle, please send selling price, rebates, doc fee, add-ons, and tax/reg for ZIP 98029.\n\n"
            "Best,\nAlex Buyer\n"
        )
        draft = {
            "listing_id": "d_long",
            "dealer_name": "Sample Kia",
            "vins": ["111AAA111AAA11111", "222BBB222BBB22222", "333CCC333CCC33333"],
            "buyer_name": "Alex Buyer",
            "buyer_zip": "98029",
            "body": long_body,
        }
        contact = {
            "first_name": "Alex",
            "last_name": "Buyer",
            "email": "alex@example.com",
            "phone": "",
            "home_zip": "98029",
        }
        compacted, changed = compact_message_for_limit(long_body, draft, 500, contact)
        self.assertTrue(changed)
        self.assertLessEqual(len(compacted), 500)
        self.assertIn("111AAA111AAA11111", compacted)
        self.assertIn("333CCC333CCC33333", compacted)
        self.assertIn("Alex Buyer", compacted)

        dealer_html = """<!doctype html><html><body><form>
          <input type="text" id="contactname" placeholder="Contact Name">
          <input type="text" id="FirstName" name="FirstName" placeholder="First Name*" maxlength="120" required>
          <input type="text" id="LastName" name="LastName" placeholder="Last Name*" maxlength="120" required>
          <input type="email" id="Email" name="Email" placeholder="Email Address*" required>
          <input type="tel" id="Phone" name="Phone" placeholder="*Phone" required>
          <input type="tel" id="Zip" name="Zip" placeholder="*Zip Code" required>
          <textarea id="Comments" name="Comments" maxlength="500"></textarea>
          <input type="text" id="ui_state" name="ui_state">
        </form></body></html>"""
        parsed = parse_html_form_fields(dealer_html, "https://dealer.example.com/contactus.aspx", draft, contact)
        roles = [r["role"] for r in parsed["fields"]]
        self.assertNotIn("full_name", roles)
        self.assertEqual(roles, ["first_name", "last_name", "email", "phone", "zip", "message"])
        by_role = {r["role"]: r for r in parsed["fields"]}
        self.assertEqual(by_role["zip"]["value"], "98029")
        self.assertEqual(by_role["email"]["value"], "alex@example.com")
        self.assertTrue(by_role["phone"]["missing_required"])
        self.assertIn("Phone", parsed["missing_required_fields"])
        self.assertFalse(parsed["ready_to_fill"])
        self.assertLessEqual(by_role["message"]["char_count"], 500)
        self.assertTrue(by_role["message"]["adjusted_for_limit"])
        self.assertEqual(parsed["over_limit_fields"], [])

    def test_autocomplete_cross_origin_iframe_and_form_submit_endpoint(self) -> None:
        draft = {
            "listing_id": "d_auto",
            "dealer_name": "Generic Dealer",
            "vins": ["111AAA111AAA11111"],
            "buyer_name": "Pat Taylor",
            "buyer_zip": "98029",
            "body": "Requesting written OTD quote.",
        }
        contact = {
            "first_name": "Pat",
            "last_name": "Taylor",
            "email": "pat@example.com",
            "phone": "555-0199",
            "home_zip": "98029",
        }
        # Generic form where field names are obfuscated hashes, only HTML5 autocomplete identifies roles.
        obfuscated_html = """<!doctype html><html><body><form>
          <input type="text" name="f_01" autocomplete="given-name" required>
          <input type="text" name="f_02" autocomplete="family-name" required>
          <input type="text" name="f_03" autocomplete="email" required>
          <input type="text" name="f_04" autocomplete="tel-national">
          <input type="text" name="f_05" autocomplete="postal-code">
          <textarea name="f_06" placeholder="Notes"></textarea>
        </form></body></html>"""
        parsed = parse_html_form_fields(obfuscated_html, "https://dealer.example.com/quote", draft, contact)
        self.assertEqual(
            [row["role"] for row in parsed["fields"]],
            ["first_name", "last_name", "email", "phone", "zip", "message"],
        )

        # Cross-origin widget detection when static HTML only has a third-party iframe.
        iframe_html = '<html><body><iframe src="https://forms.example-crm.com/embed/123"></iframe></body></html>'
        parsed_iframe = parse_html_form_fields(iframe_html, "https://dealer.example.com/contact", draft, contact)
        self.assertEqual(parsed_iframe["status"], "dynamic_form")
        self.assertEqual(parsed_iframe["cross_origin_frames"], 1)
        self.assertIn("Embedded Frame", parsed_iframe["badge"])

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile_dir = root / "profile"
            drafts_dir = root / "drafts"
            profile_dir.mkdir(parents=True)
            drafts_dir.mkdir(parents=True)
            (profile_dir / "preferences.toml").write_text('[buyer]\nbuyer_name = "Pat Taylor"\nhome_zip = "98029"\n', encoding="utf-8")
            save_draft(
                drafts_dir / "01_dealer.json",
                {
                    "listing_id": "d_auto",
                    "dealer_name": "Generic Dealer",
                    "dealer_contact_url": "https://dealer.example.com/quote",
                    "to_email": "",
                    "subject": "OTD Request",
                    "body": "Requesting written OTD quote.",
                    "buyer_name": "Pat Taylor",
                    "buyer_zip": "98029",
                    "approved": False,
                    "status": "draft",
                },
            )
            server, _ = _create_review_server(profile_dir, drafts_dir)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_address[1]}"
                with patch(
                    "scripts.mail_manager.fill_contact_form_in_browser",
                    return_value={"ok": True, "submitted": False, "has_captcha": False, "message": "Filled only."},
                ) as mock_fill:
                    req_only = urllib.request.Request(
                        f"{base}/api/form/fill",
                        data=json.dumps({"index": 0, "submit": False}).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req_only, timeout=5) as resp_only:
                        res_only = json.loads(resp_only.read().decode("utf-8"))
                self.assertFalse(res_only["submitted"])
                self.assertEqual(res_only["draft"]["status"], "draft")
                self.assertFalse(mock_fill.call_args.kwargs["submit"])

                with patch(
                    "scripts.mail_manager.fill_contact_form_in_browser",
                    return_value={"ok": True, "submitted": True, "has_captcha": False, "message": "Submitted."},
                ) as mock_submit:
                    req_sub = urllib.request.Request(
                        f"{base}/api/form/fill",
                        data=json.dumps({"index": 0, "submit": True, "consent_acknowledged": True}).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req_sub, timeout=5) as resp_sub:
                        res_sub = json.loads(resp_sub.read().decode("utf-8"))
                self.assertTrue(res_sub["submitted"])
                self.assertEqual(res_sub["draft"]["status"], "sent")
                self.assertTrue(res_sub["draft"]["approved"])
                self.assertTrue(mock_submit.call_args.kwargs["submit"])
                self.assertTrue(mock_submit.call_args.kwargs["consent_acknowledged"])
            finally:
                server.shutdown()
                server.server_close()

        consent_html = """<!doctype html><html><body><form>
          <input type="text" name="FirstName" required>
          <input type="email" name="Email" required>
          <input type="checkbox" id="agree_req" name="HyundaiAgree" required>
          <label for="agree_req">I agree to terms</label>
          <input type="checkbox" id="promo_opt" name="TCPA_OptIn">
          <label for="promo_opt">Send promos</label>
          <textarea name="Comments"></textarea>
        </form></body></html>"""
        consent_parsed = parse_html_form_fields(consent_html, "https://dealer.example.com/contact", draft, contact)
        self.assertEqual(len(consent_parsed["required_checkboxes"]), 1)
        self.assertIn("I agree to terms", consent_parsed["required_checkboxes"][0]["box_name"])

        fake_cdp = MagicMock()
        fake_cdp.eval.side_effect = [{"loading": False, "captchaChallenge": False, "errMsgs": ["Phone invalid"], "confirmed": False}]
        confirmed, post_cap, errs = _verify_submission_after_click(fake_cdp, "https://dealer.example.com/contact", "1")
        self.assertFalse(confirmed)
        self.assertFalse(post_cap)
        self.assertEqual(errs, ["Phone invalid"])

        fake_cdp_ok = MagicMock()
        fake_cdp_ok.eval.side_effect = [{"loading": False, "captchaChallenge": False, "errMsgs": [], "confirmed": True}]
        confirmed_ok, post_cap_ok, errs_ok = _verify_submission_after_click(
            fake_cdp_ok, "https://dealer.example.com/contact", "1"
        )
        self.assertTrue(confirmed_ok)
        self.assertFalse(post_cap_ok)
        self.assertEqual(errs_ok, [])

        # Frozen page / consecutive TimeoutError detection must abort cleanly without looping forever.
        fake_cdp_frozen = MagicMock()
        fake_cdp_frozen.dialog_messages = []
        fake_cdp_frozen.eval.side_effect = TimeoutError("timed out")
        frozen_ok, frozen_cap, frozen_errs = _verify_submission_after_click(
            fake_cdp_frozen, "https://dealer.example.com/contact", "1"
        )
        self.assertFalse(frozen_ok)
        self.assertFalse(frozen_cap)
        self.assertEqual(fake_cdp_frozen.eval.call_count, 2)
        self.assertTrue(any("stopped responding" in msg for msg in frozen_errs))

        # Captured native JS alert() message should surface cleanly instead of hanging.
        fake_cdp_alert = MagicMock()
        fake_cdp_alert.dialog_messages = ["An error occurred sending the message."]
        fake_cdp_alert.eval.return_value = {"loading": False, "confirmed": False, "errMsgs": []}
        alert_ok, _, alert_errs = _verify_submission_after_click(
            fake_cdp_alert, "https://dealer.example.com/contact", "1"
        )
        self.assertFalse(alert_ok)
        self.assertEqual(alert_errs, ["An error occurred sending the message."])

    def test_phone_privacy_prefs_and_server_background_queue_lifecycle(self) -> None:
        draft = {
            "listing_id": "d_pref",
            "dealer_name": "Privacy Auto",
            "vins": ["222BBB222BBB22222"],
            "buyer_name": "Pat Taylor",
            "buyer_zip": "98029",
            "body": "Requesting written OTD quote.",
        }
        contact_req_only = {
            "first_name": "Pat",
            "last_name": "Taylor",
            "email": "pat@example.com",
            "phone": "555-0199",
            "home_zip": "98029",
            "phone_only_if_required": True,
        }
        opt_phone_html = """<!doctype html><html><body><form>
          <input type="text" name="FirstName" required>
          <input type="email" name="Email" required>
          <input type="tel" name="Phone" placeholder="Phone (optional)">
          <textarea name="Comments"></textarea>
        </form></body></html>"""
        parsed_opt = parse_html_form_fields(opt_phone_html, "https://dealer.example.com/opt", draft, contact_req_only)
        rows_opt = {row["role"]: row for row in parsed_opt["fields"]}
        self.assertEqual(rows_opt["phone"]["char_count"], 0)
        self.assertIn("left blank", rows_opt["phone"]["value"])
        self.assertFalse(rows_opt["phone"]["missing_required"])

        req_phone_html = opt_phone_html.replace('name="Phone"', 'name="Phone" required')
        parsed_req = parse_html_form_fields(req_phone_html, "https://dealer.example.com/req", draft, contact_req_only)
        rows_req = {row["role"]: row for row in parsed_req["fields"]}
        self.assertEqual(rows_req["phone"]["value"], "555-0199")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile_dir = root / "profile"
            drafts_dir = root / "drafts"
            profile_dir.mkdir(parents=True)
            drafts_dir.mkdir(parents=True)
            (profile_dir / "preferences.toml").write_text(
                '[buyer]\nbuyer_name = "Pat Taylor"\nhome_zip = "98029"\ninclude_phone = false\n',
                encoding="utf-8",
            )
            save_draft(
                drafts_dir / "01_dealer.json",
                {
                    "listing_id": "d_q1",
                    "dealer_name": "Dealer One",
                    "dealer_contact_url": "https://dealer1.example.com/contact",
                    "to_email": "",
                    "subject": "OTD Request",
                    "body": "Please send OTD.\n\nBest,\nPat Taylor\n555-0199\n",
                    "buyer_name": "Pat Taylor",
                    "buyer_zip": "98029",
                    "approved": False,
                    "status": "draft",
                },
            )
            save_draft(
                drafts_dir / "02_dealer.json",
                {
                    "listing_id": "d_q2",
                    "dealer_name": "Dealer Two",
                    "dealer_contact_url": "https://dealer2.example.com/contact",
                    "to_email": "",
                    "subject": "OTD Request",
                    "body": "Please send OTD.\n\nBest,\nPat Taylor\n555-0199\n",
                    "buyer_name": "Pat Taylor",
                    "buyer_zip": "98029",
                    "approved": False,
                    "status": "draft",
                },
            )

            server, srv_state = _create_review_server(profile_dir, drafts_dir)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            gate = threading.Event()
            try:
                base = f"http://127.0.0.1:{server.server_address[1]}"
                # Toggling omit_phone_in_text strips phone from unsent signoff while preserving stored phone.
                req_contact = urllib.request.Request(
                    f"{base}/api/contact/update",
                    data=json.dumps(
                        {
                            "first_name": "Pat",
                            "last_name": "Taylor",
                            "email": "pat@example.com",
                            "phone": "555-0199",
                            "omit_phone_in_text": True,
                            "phone_only_if_required": True,
                        }
                    ).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_contact, timeout=5) as resp_c:
                    c_payload = json.loads(resp_c.read().decode("utf-8"))
                self.assertEqual(c_payload["contact"]["phone"], "555-0199")
                self.assertTrue(c_payload["contact"]["omit_phone_in_text"])
                self.assertNotIn("555-0199", c_payload["drafts"][0]["body"])

                def _slow_submit(url: str, *args: object, **kwargs: object) -> dict[str, object]:
                    gate.wait(timeout=3.0)
                    return {"ok": True, "submitted": True, "has_captcha": False, "timed_out": False, "cancelled": False, "message": f"Sent {url}"}

                with patch("scripts.mail_manager.fill_contact_form_in_browser", side_effect=_slow_submit):
                    for idx in (0, 1):
                        req_q = urllib.request.Request(
                            f"{base}/api/form/queue",
                            data=json.dumps({"index": idx}).encode(),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        urllib.request.urlopen(req_q, timeout=5).read()

                    req_fin = urllib.request.Request(
                        f"{base}/api/finish",
                        data=json.dumps({"action": "done", "background": "continue"}).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req_fin, timeout=5) as resp_f:
                        fin_data = json.loads(resp_f.read().decode("utf-8"))
                    self.assertTrue(fin_data["closing_window"])
                    self.assertFalse(srv_state["done_event"].is_set())

                    gate.set()
                    self.assertTrue(srv_state["done_event"].wait(timeout=4.0))

                with urllib.request.urlopen(f"{base}/api/state", timeout=5) as resp_s:
                    final_state = json.loads(resp_s.read().decode("utf-8"))
                self.assertEqual([d["status"] for d in final_state["drafts"]], ["sent", "sent"])

                # Cancel-skip endpoint resets queued items and marks skipped cleanly.
                req_upd = urllib.request.Request(
                    f"{base}/api/draft/update",
                    data=json.dumps({"index": 0, "status": "draft", "approved": False}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req_upd, timeout=5).read()
                req_can = urllib.request.Request(
                    f"{base}/api/form/queue/cancel",
                    data=json.dumps({"listing_id": "d_q1", "mark_skipped": True}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_can, timeout=5) as resp_can:
                    can_data = json.loads(resp_can.read().decode("utf-8"))
                self.assertTrue(can_data["ok"])

                # Mismatched listing_id on /api/draft/update must fail instead of overwriting another dealer's text.
                req_bad_lid = urllib.request.Request(
                    f"{base}/api/draft/update",
                    data=json.dumps({"index": 1, "listing_id": "d_q1", "subject": "Corrupted"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_err:
                    urllib.request.urlopen(req_bad_lid, timeout=5)
                self.assertEqual(ctx_err.exception.code, 400)
            finally:
                gate.set()
                srv_state["queue_state"]["stop_worker"].set()
                srv_state["queue_state"]["wakeup"].set()
                server.shutdown()
                server.server_close()

        autofill_js = _build_browser_autofill_script(draft, contact_req_only, consent_acknowledged=True)
        self.assertIn('FocusEvent("focusout", { bubbles: true })', autofill_js)
        self.assertIn('FocusEvent("focus", { bubbles: false })', autofill_js)
        readiness_js = _build_submit_readiness_script()
        self.assertIn("DealeronLead", readiness_js)
        self.assertIn("focusout", readiness_js)
        self.assertIn(".dealerOnform", readiness_js)

        formless_html = """<!doctype html><html><body>
        <header><button type="submit" class="navsearch-button">Search</button></header>
        <div class="dealerOnform" id="ContactSales">
          <input type="text" id="field1" name="field1" placeholder="First Name" required>
          <input type="text" id="field2" name="field2" placeholder="Last Name" required>
          <input type="email" id="field4" name="field4" placeholder="Email" required>
          <textarea id="field5" name="field5" placeholder="Comments"></textarea>
          <input type="button" id="submit" name="submit" value="Submit">
        </div></body></html>"""
        formless_parsed = parse_html_form_fields(formless_html, "https://dealer.example.com/sales-contact-us.html", draft, contact_req_only)
        self.assertEqual(formless_parsed["status"], "form_detected")
        self.assertEqual(
            [row["role"] for row in formless_parsed["fields"]],
            ["first_name", "last_name", "email", "message"],
        )
        submit_js = _build_submit_button_coords_script()
        self.assertIn("input[type='button']", submit_js)
        self.assertIn("chromeSel", submit_js)
        self.assertIn("search", submit_js)
        confirm_js = _build_post_submit_confirm_script("https://dealer.example.com/sales-contact-us.html")
        self.assertIn(".dealerOnform", confirm_js)

    def test_search_coverage_conquest_html_reply_and_followup_composer(self) -> None:
        html_msg = email.message.EmailMessage()
        html_msg["From"] = '"Harper Barlowe - Kia of Puyallup" <sales@kiaofpuyallup.example>'
        html_msg["Reply-To"] = "harper@kiaofpuyallup.example"
        html_msg["Subject"] = "Your Sportage Quote"
        html_msg.set_content(
            "<html><head><style>.x{color:red}</style></head><body>"
            "<p>Hi Joshua, would you be open to a quick phone call on VIN 111AAA111AAA11111?</p></body></html>",
            subtype="html",
        )
        extracted = _extract_plain_body(html_msg)
        self.assertIn("quick phone call", extracted)
        self.assertNotIn("color:red", extracted)
        parsed = parse_dealer_reply(extracted)
        self.assertEqual(parsed["reply_kind"], "phone_deflection")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            prof = root / "profile"
            drafts_dir = root / "drafts"
            out_dir = root / "out"
            prof.mkdir(parents=True)
            drafts_dir.mkdir(parents=True)
            (prof / "preferences.toml").write_text(
                '[buyer]\nprofile_name = "t"\nbuyer_name = "Pat Taylor"\nhome_zip = "98029"\nmax_drive_miles = 185.0\nmax_drive_hours = 3.0\ninclude_phone = false\n'
                '[features]\nrequired = ["hybrid", "awd"]\n[scope]\nmin_year = 2026\nmax_year = 2027\n',
                encoding="utf-8",
            )
            (prof / "market.toml").write_text("[tax]\nsales_tax_rate = 0.10\n[fees]\ndoc_fee_cap_usd = 200.0\n", encoding="utf-8")
            (prof / "trims.toml").write_text(
                '[[trims]]\nid = "kia_sxp"\nmake = "Kia"\nmodel = "Sportage"\nyear = 2027\ntrim = "SX-P"\n'
                'msrp_usd = 42000\nmpg_combined = 35\ncargo_behind_2nd_cuft = 39.6\nfeatures = ["hybrid", "awd"]\n'
                '[[trims]]\nid = "toyota_rav"\nmake = "Toyota"\nmodel = "RAV4"\nyear = 2026\ntrim = "XSE"\n'
                'msrp_usd = 48000\nmpg_combined = 41\ncargo_behind_2nd_cuft = 37.8\nfeatures = ["hybrid", "awd"]\n',
                encoding="utf-8",
            )
            (prof / "listings.toml").write_text(
                '[[listings]]\nid = "k1"\ntrim_id = "kia_sxp"\nyear = 2027\nvin = "111AAA111AAA11111"\ndealer_name = "Kia Store"\n'
                'dealer_city = "Puyallup"\ndealer_state = "WA"\ndistance_miles = 35\ndrive_hours = 0.7\nasking_price_usd = 40000\nurl = "https://k.example/1"\nurl_status = 200\n'
                '[[listings]]\nid = "t1"\ntrim_id = "toyota_rav"\nyear = 2026\nvin = "222BBB222BBB22222"\ndealer_name = "Toyota Store"\n'
                'dealer_city = "Seattle"\ndealer_state = "WA"\ndistance_miles = 18\ndrive_hours = 0.4\nasking_price_usd = 47000\nurl = "https://t.example/1"\nurl_status = 200\n',
                encoding="utf-8",
            )
            (prof / "search_log.toml").write_text(
                '[summary]\nradius_miles = 185.0\nradius_hours = 3.0\nregion_covered = "Seattle-Portland"\n'
                '[[dealers]]\ndealer_name = "Kia Store"\nbrand = "Kia"\ncity = "Puyallup"\nstate = "WA"\ndistance_miles = 35\nvehicles_scanned = 12\nvehicles_matching = 1\nvehicles_discarded = 11\ndiscard_reasons = "lower trims"\n'
                '[[dealers]]\ndealer_name = "Toyota Store"\nbrand = "Toyota"\ncity = "Seattle"\nstate = "WA"\ndistance_miles = 18\nvehicles_scanned = 18\nvehicles_matching = 1\nvehicles_discarded = 17\ndiscard_reasons = "missing 360 camera"\n',
                encoding="utf-8",
            )
            (prof / ".mail_account.json").write_text(
                json.dumps({"email": "buyer@example.com", "password": "pw", "imap_host": "imap.example.com", "imap_port": 993}),
                encoding="utf-8",
            )

            inp = resolved_inputs(load_profile(prof), "v")
            res = score_listings(inp)
            self.assertEqual(res["coverage"]["dealers_checked"], 2)
            self.assertEqual(res["coverage"]["total_vehicles_scanned"], 30)
            self.assertEqual(res["coverage"]["eligible_kept"], 2)
            self.assertEqual(res["coverage"]["discarded_total"], 28)

            write_report(res, [], inp, out_dir)
            self.assertIn("Search Coverage & Funnel Audit", (out_dir / "report.md").read_text(encoding="utf-8"))

            written = write_outreach_drafts(res, inp, drafts_dir, top_n=1, include_conquest=True)
            self.assertEqual(written, 2)
            loaded = [d for _, d in load_drafts(drafts_dir)]
            toyota_draft = next(d for d in loaded if d["listing_id"] == "t1")
            self.assertEqual(toyota_draft["strategy"], "conquest_anchor")
            self.assertIn("competitive", toyota_draft["body"])

            for p, d in load_drafts(drafts_dir):
                d["status"] = "sent"
                save_draft(p, d)

            class _FakeImap:
                def __init__(self, *args: object, **kwargs: object) -> None:
                    self.selected = False
                def __enter__(self) -> Self:
                    return self
                def __exit__(self, *args: object) -> None:
                    self.selected = False
                def login(self, user: str, pw: str) -> None:
                    self.selected = bool(user and pw)
                def select(self, box: str) -> None:
                    self.selected = bool(box)
                def search(self, charset: object, crit: str) -> tuple[str, list[bytes]]:
                    return "OK", [b"1"]
                def fetch(self, num: bytes, fmt: str) -> tuple[str, list[tuple[bytes, bytes]]]:
                    return "OK", [(b"1", bytes(html_msg))]

            with patch("scripts.mail_manager.imaplib.IMAP4_SSL", _FakeImap):
                sync_res = sync_inbox_replies(prof, drafts_dir)
            self.assertEqual(sync_res["matched"], 1)
            self.assertTrue(sync_res["negotiation"]["wait_recommended"])
            updated_k1 = next(d for d in sync_res["drafts"] if d["listing_id"] == "k1")
            self.assertEqual(updated_k1["to_email"], "harper@kiaofpuyallup.example")
            self.assertEqual(updated_k1["last_reply"]["reply_kind"], "phone_deflection")

            subj, body, strategy = compose_followup_draft(prof, updated_k1, sync_res["drafts"])
            self.assertEqual(strategy, "email_only_followup")
            self.assertIn("over email", body)
            self.assertTrue(subj.startswith("Re:"))

            append_quote_toml(prof, {"listing_id": "t1", "quoted_otd_usd": 43200.0, "retrieved": "2026-12-25"})
            updated_k1["last_reply"]["reply_kind"] = "written_quote"
            neg_state = build_negotiation_state(prof, drafts_dir)
            self.assertEqual(neg_state["best_quoted_otd_usd"], 43200.0)
            _, counter_body, counter_strat = compose_followup_draft(prof, updated_k1, sync_res["drafts"])
            self.assertEqual(counter_strat, "round2_counter")
            self.assertIn("$43,200", counter_body)


if __name__ == "__main__":
    unittest.main()
