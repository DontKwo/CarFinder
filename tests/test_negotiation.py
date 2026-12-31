import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from carkit.inputs import load_profile, resolved_inputs
from carkit.model import score_listings
from carkit.report import write_outreach_drafts, write_report
from scripts.mail_manager import _apply_mail_replies, load_drafts, parse_dealer_reply, save_draft


class NegotiationWorkflowTests(unittest.TestCase):
    def test_report_only_compares_itemized_live_offers_on_same_trim(self) -> None:
        inp = resolved_inputs(load_profile(Path("data/sample_profile")), "v")
        lead = dict(inp["listings"][0], id="lead", dealer_name="Able Motors", url_status=200)
        inp["listings"] = [lead] + [
            dict(lead, id=lid, dealer_name=dealer, vin=f"1SAMPLE{serial + 100:010d}", sold=lid == "sold")
            for serial, (lid, dealer) in enumerate((("peer", "Baker Motors"), ("extra", "ABLE Motors"), ("sold", "Closed Motors"),
                                                   ("finance", "Conditional Motors"), ("incomplete", "Missing Motors")))
        ]
        quote = {"quoted_selling_price_usd": 40000, "quoted_otd_usd": 44700, "sales_tax_usd": 4000,
                 "reg_fees_usd": 500, "doc_fee_usd": 200, "addons_usd": 0, "other_fees_usd": 0, "rebates_included_usd": 0}
        inp["quotes"] = [dict(quote, listing_id=lid) for lid in ("lead", "extra", "sold", "finance")]
        inp["quotes"][-1]["financing_required"] = True
        inp["quotes"].append(dict(quote, listing_id="peer", quoted_selling_price_usd=40500, quoted_otd_usd=45200))
        inp["quotes"].append(dict(quote, listing_id="incomplete", quoted_otd_usd=43000, reg_fees_usd=None))
        with tempfile.TemporaryDirectory() as root:
            out = Path(root)
            write_report(score_listings(inp), [], inp, out)
            report = (out / "report.md").read_text(encoding="utf-8")
            self.assertIn("Written Quote Scorecard", report)
            self.assertIn("Baker Motors $45,200.00 ($500.00 more)", report)
            self.assertIn("registration/title", report)
            self.assertIn("financing required", report)
            self.assertIn("sold", report)
            self.assertIn("Before You Sign", report)

    def test_mail_only_counters_after_two_reconciled_offers(self) -> None:
        def offer(number: int, selling: int, total: int, suffix: str = "") -> EmailMessage:
            message = EmailMessage()
            message["From"] = f"sales{number}@example.test"
            message["To"] = "buyer@example.test"
            message["Subject"] = f"Quote {number}"
            message["Message-ID"] = f"<dealer{number}@example.test>"
            message["In-Reply-To"] = f"<buyer{number}@example.test>"
            message["Date"] = "Sun, 20 Dec 2026 10:00:00 +0000"
            message.set_content(f"Selling price: ${selling:,}.\nRebates: $0\nAdd-ons: $0\nDoc fees: $200\nOther fees: $0\n"
                                f"Sales tax: $4,000\nTitle: $100\nRegistration: $400\nOut-the-door: ${total:,}.\n{suffix}")
            return message

        for lead_total, suffix, expected in ((44700, "", "round2_counter"), (44699, "", "quote_clarification"),
                                              (44700, "Offer expires 2000-01-01.", "quote_clarification"),
                                              (44700, "Valid until Friday.", "quote_clarification"),
                                              (44700, "VIN 1SAMPLE0000000009.", "quote_clarification"),
                                              (44700, "Requires dealer financing.", "quote_clarification")):
            with self.subTest(lead_total=lead_total, suffix=suffix), tempfile.TemporaryDirectory() as root:
                profile = Path(root)
                listings = []
                for number in (1, 2):
                    lid = f"car{number}"
                    vin = f"1SAMPLE{number:010d}"
                    listings.append(f'[[listings]]\nid = "{lid}"\ndealer_name = "Dealer {number}"\nvin = "{vin}"\n'
                                    'year = 2027\ntrim_id = "hybrid"\nurl_status = 200\n')
                    save_draft(profile / f"0{number}_{lid}.json", {"listing_id": lid, "dealer_name": f"Dealer {number}",
                               "vin": vin, "status": "sent", "to_email": f"sales{number}@example.test", "subject": "Quote",
                               "body": "Please email your itemized quote.", "message_id": f"<buyer{number}@example.test>"})
                (profile / "listings.toml").write_text("\n".join(listings), encoding="utf-8")
                state = _apply_mail_replies(profile, profile, "buyer@example.test", [], [offer(1, 40000, lead_total, suffix), offer(2, 40500, 45200)])
                self.assertEqual(state["negotiation"]["wait_recommended"], expected != "round2_counter")
                peer = state["drafts"][1]
                if expected == "round2_counter":
                    self.assertEqual(peer["strategy"], expected)
                    self.assertIn("Dealer 2 $45,200 ($500 more)", state["negotiation"]["advice"])
                    self.assertIn("beat $44,700", peer["body"])
                    self.assertNotIn("Dealer 1", peer["body"])
                    self.assertFalse(peer["approved"])
                else:
                    self.assertEqual(peer["status"], "sent")
                    self.assertNotIn("$44,", peer["body"])

    def test_incomplete_quotes_and_monthly_payments_do_not_become_offers(self) -> None:
        for message in ("Out-the-door: $42,000 before taxes and fees. Payment: $650/mo.",
                        "Out-the-door $699 per month for 72 months.",
                        "Amount financed: $42,000. Monthly payment: $699 for 72 months."):
            with self.subTest(message=message):
                self.assertEqual(parse_dealer_reply(message)["reply_kind"], "payment_only")
                self.assertIsNone(parse_dealer_reply(message)["quoted_otd_usd"])
        for message in ("Did another dealer quote $42,000 out the door?", "Out-the-door: $42K.",
                        "Out-the-door $42,100 or $43,200 out the door."):
            with self.subTest(message=message):
                self.assertIsNone(parse_dealer_reply(message)["quoted_otd_usd"])
        with tempfile.TemporaryDirectory() as root:
            profile = Path(root)
            path = profile / "01_car.json"
            save_draft(path, {"listing_id": "car", "status": "sent", "to_email": "sales@example.test",
                              "subject": "Out-the-door quote", "body": "Please send the price.", "message_id": "<buyer@example.test>"})
            payment = EmailMessage()
            payment["From"] = "sales@example.test"
            payment["To"] = "buyer@example.test"
            payment["Subject"] = "Your quote"
            payment["Message-ID"] = "<dealer@example.test>"
            payment["In-Reply-To"] = "<buyer@example.test>"
            payment["Date"] = "Sun, 20 Dec 2026 10:00:00 +0000"
            payment.set_content("I can get your payment to $699 per month with $5,000 down.")
            state = _apply_mail_replies(profile, profile, "buyer@example.test", [], [payment])
            self.assertEqual(state["staged"], 1)
            self.assertEqual(state["quotes_logged"], 0)
            draft = state["drafts"][0]
            self.assertIn("before discussing payments", draft["body"])
            self.assertNotIn("$699", draft["body"])
            self.assertFalse(draft["approved"])
            self.assertEqual(_apply_mail_replies(profile, profile, "buyer@example.test", [], [payment])["staged"], 0)

    def test_new_outreach_never_leaks_a_target_or_rewrites_reviewed_mail(self) -> None:
        inp = resolved_inputs(load_profile(Path("data/sample_profile")), "v")
        inp["preferences"]["outreach"] = {"include_target_in_first_email": True}
        results = score_listings(inp)
        with tempfile.TemporaryDirectory() as root:
            out = Path(root)
            write_outreach_drafts(results, inp, out, top_n=1)
            path, draft = load_drafts(out)[0]
            self.assertNotIn("fair market target", draft["body"].lower())
            self.assertNotIn("promotional APR", draft["body"])
            self.assertIn("separately", draft["body"])
            draft.update(body="Hand-edited reply", approved=True, attachments=[{"name": "proof.png"}],
                         followup_source_id="<dealer@example.test>")
            save_draft(path, draft)
            prior = path.read_bytes()
            extra: dict[str, Any] = dict(draft, listing_id="historical", status="sent")
            save_draft(out / "40_historical.json", extra)
            write_outreach_drafts(results, inp, out, top_n=1)
            self.assertEqual(path.read_bytes(), prior)
            self.assertEqual(len(load_drafts(out)), 2)
