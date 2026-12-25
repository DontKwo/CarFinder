"""Friendly email setup, draft viewer/editor, approval-gated sender, and reply monitor."""

import argparse
import email
import email.header
import email.utils
import getpass
import html as html_lib
import imaplib
import importlib
import json
import os
import re
import smtplib
import ssl
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import UTC, datetime
from email.message import EmailMessage
from functools import lru_cache
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_form_helper = importlib.import_module("scripts.form_helper" if __package__ == "scripts" else "form_helper")
fill_contact_form_in_browser = _form_helper.fill_contact_form_in_browser
find_chromium_executable = _form_helper.find_chromium_executable
inspect_all_contact_forms = _form_helper.inspect_all_contact_forms
inspect_contact_form = _form_helper.inspect_contact_form
resolve_form_url = _form_helper.resolve_form_url

PROVIDER_SETTINGS: dict[str, dict[str, Any]] = {
    "gmail": {"smtp_host": "smtp.gmail.com", "smtp_port": 465, "imap_host": "imap.gmail.com", "imap_port": 993},
    "outlook": {
        "smtp_host": "smtp-mail.outlook.com",
        "smtp_port": 587,
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
    },
    "yahoo": {"smtp_host": "smtp.mail.yahoo.com", "smtp_port": 465, "imap_host": "imap.mail.yahoo.com", "imap_port": 993},
    "icloud": {"smtp_host": "smtp.mail.me.com", "smtp_port": 587, "imap_host": "imap.mail.me.com", "imap_port": 993},
}

OTD_RE = re.compile(r"(?:out[- ]the[- ]door|otd|total(?:\s+cash)?\s+price)\D{0,25}\$([0-9]{2},[0-9]{3}(?:\.[0-9]{2})?)", re.IGNORECASE)
SELLING_RE = re.compile(r"(?:selling\s+price|sale\s+price|vehicle\s+price|our\s+price)\D{0,25}\$([0-9]{2},[0-9]{3}(?:\.[0-9]{2})?)", re.IGNORECASE)
DOC_RE = re.compile(r"(?:doc(?:umentation)?\s+fee)\D{0,20}\$([0-9]{2,4}(?:\.[0-9]{2})?)", re.IGNORECASE)
ADDON_RE = re.compile(r"(?:add[- ]?ons?|accessories)\D{0,20}\$([0-9,]{1,6}(?:\.[0-9]{2})?)", re.IGNORECASE)
REBATE_RE = re.compile(r"(?:rebate|incentive|bonus\s+cash)\D{0,20}\$([0-9,]{1,5}(?:\.[0-9]{2})?)", re.IGNORECASE)
PHONE_DEFLECT_RE = re.compile(r"quick\s+phone\s+call|hop\s+on\s+a\s+call|schedule\s+a\s+call|best\s+(?:number|time)\s+to\s+(?:call|reach)", re.IGNORECASE)
VIN_RE = re.compile(r"\b([A-HJ-NPR-Z0-9]{17})\b")


def infer_provider(address: str) -> str:
    """Detect common email providers from an email address."""
    domain = address.split("@")[-1].lower().strip()
    if "gmail" in domain or "googlemail" in domain:
        return "gmail"
    if any(tok in domain for tok in ("outlook", "hotmail", "live.com", "msn.com")):
        return "outlook"
    if "yahoo" in domain:
        return "yahoo"
    if any(tok in domain for tok in ("icloud", "me.com", "mac.com")):
        return "icloud"
    return "custom"


def mail_config_path(profile_dir: Path) -> Path:
    """Return gitignored local email configuration path inside a profile folder."""
    return profile_dir / ".mail_account.json"


def contact_config_path(profile_dir: Path) -> Path:
    """Return gitignored local buyer contact path for form auto-fill inside a profile folder."""
    return profile_dir / ".ui_contact.local.json"


def load_contact_profile(profile_dir: Path) -> dict[str, Any]:
    """Load editable contact details and phone-handling preferences."""
    buyer: dict[str, Any] = {}
    prefs_path = profile_dir / "preferences.toml"
    if prefs_path.exists():
        with prefs_path.open("rb") as fh:
            buyer = tomllib.load(fh).get("buyer", {})
    full_name = str(buyer.get("buyer_name", "")).strip()
    parts = full_name.split(maxsplit=1)
    include_phone = bool(buyer.get("include_phone", True))
    contact: dict[str, Any] = {
        "first_name": parts[0] if parts else "",
        "last_name": parts[1] if len(parts) > 1 else "",
        "email": str(buyer.get("buyer_email", "")).strip(),
        "phone": str(buyer.get("buyer_phone", "")).strip(),
        "home_zip": str(buyer.get("home_zip", "")).strip(),
        "omit_phone_in_text": not include_phone,
        "phone_only_if_required": not include_phone,
    }
    cfg_path = mail_config_path(profile_dir)
    if not contact["email"] and cfg_path.exists():
        try:
            contact["email"] = str(json.loads(cfg_path.read_text(encoding="utf-8")).get("email", "")).strip()
        except (OSError, ValueError):
            contact["email"] = ""
    local_path = contact_config_path(profile_dir)
    if local_path.exists():
        try:
            overrides = json.loads(local_path.read_text(encoding="utf-8"))
            for key in ("first_name", "last_name", "email", "phone", "home_zip"):
                if key in overrides:
                    contact[key] = str(overrides[key]).strip()
            for bool_key in ("omit_phone_in_text", "phone_only_if_required"):
                if bool_key in overrides:
                    contact[bool_key] = bool(overrides[bool_key])
        except (OSError, ValueError):
            return contact
    return contact


def _rewrite_draft_signoff(body: str, full_name: str, phone: str) -> str:
    """Update the trailing signoff block (`Best,` or `Thank you,`) while honoring omit-phone settings."""
    pattern = re.compile(r"(Best,|Thank you,)\s*\n[^\n]*(?:\n[^\n]+)?\s*$")
    match = pattern.search(body.rstrip() + "\n")
    greeting = match.group(1) if match else "Best,"
    replacement = f"{greeting}\n{full_name or '[Your Name]'}"
    if phone:
        replacement += f"\n{phone}"
    updated, count = pattern.subn(replacement + "\n", body.rstrip() + "\n")
    return updated if count else body


def save_contact_profile(profile_dir: Path, drafts_dir: Path, payload: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Save contact details and phone-privacy toggles locally and refresh unsent draft signoffs."""
    current = load_contact_profile(profile_dir)
    for key in ("first_name", "last_name", "email", "phone"):
        if key in payload:
            current[key] = str(payload[key]).strip()
    for bool_key in ("omit_phone_in_text", "phone_only_if_required"):
        if bool_key in payload:
            current[bool_key] = bool(payload[bool_key])
    contact_config_path(profile_dir).write_text(json.dumps(current, indent=2), encoding="utf-8")

    full_name = f"{current['first_name']} {current['last_name']}".strip()
    signoff_phone = "" if current.get("omit_phone_in_text") else str(current.get("phone", "")).strip()
    updated_drafts: list[dict[str, Any]] = []
    for path, draft in load_drafts(drafts_dir):
        if draft.get("status") != "sent":
            new_body = _rewrite_draft_signoff(draft.get("body", ""), full_name, signoff_phone)
            if new_body != draft.get("body"):
                draft["body"] = new_body
                save_draft(path, draft)
        updated_drafts.append(draft)
    return current, updated_drafts


def load_drafts(drafts_dir: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Load draft JSON files paired with their file paths."""
    items: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(drafts_dir.glob("*.json")):
        if path.name.startswith("."):
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and "listing_id" in payload:
            items.append((path, payload))
    return items


def save_draft(json_path: Path, payload: dict[str, Any]) -> None:
    """Persist an updated draft JSON, TXT preview, and one-click EML file."""
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    txt_path = json_path.with_suffix(".txt")
    recipient = payload.get("to_email") or "<dealer-internet-sales>"
    txt_path.write_text(f"To: {recipient}\nSubject: {payload['subject']}\n\n{payload['body']}", encoding="utf-8")
    eml = EmailMessage()
    eml["To"] = payload.get("to_email", "")
    eml["Subject"] = payload["subject"]
    eml.set_content(payload["body"])
    json_path.with_suffix(".eml").write_bytes(bytes(eml))


def parse_dealer_reply(body_text: str) -> dict[str, Any]:
    """Extract OTD, selling price, doc fee, add-ons, VIN, and reply intent from dealer email text."""
    def _num(pattern: re.Pattern[str]) -> float | None:
        match = pattern.search(body_text)
        return float(match.group(1).replace(",", "")) if match else None

    vin_match = VIN_RE.search(body_text)
    quoted_otd = _num(OTD_RE)
    quoted_selling = _num(SELLING_RE)
    if quoted_otd or quoted_selling:
        reply_kind = "written_quote"
    elif PHONE_DEFLECT_RE.search(body_text):
        reply_kind = "phone_deflection"
    else:
        reply_kind = "ack_pending"

    return {
        "quoted_otd_usd": quoted_otd,
        "quoted_selling_price_usd": quoted_selling,
        "doc_fee_usd": _num(DOC_RE),
        "addons_usd": _num(ADDON_RE),
        "rebates_included_usd": _num(REBATE_RE),
        "vin": vin_match.group(1) if vin_match else None,
        "reply_kind": reply_kind,
    }


def append_quote_toml(profile_dir: Path, quote_entry: dict[str, Any]) -> Path:
    """Append a parsed dealer quote block into data/<profile>/quotes.toml without duplicating."""
    quotes_path = profile_dir / "quotes.toml"
    existing = quotes_path.read_text(encoding="utf-8") if quotes_path.exists() else ""
    if existing and quote_entry.get("listing_id") and quote_entry.get("quoted_otd_usd"):
        lid_token = f'listing_id = "{quote_entry["listing_id"]}"'
        otd_token = f"quoted_otd_usd = {quote_entry['quoted_otd_usd']}"
        if lid_token in existing and otd_token in existing:
            return quotes_path
    lines = ["\n[[quotes]]"]
    for key, value in quote_entry.items():
        if value is None:
            continue
        if isinstance(value, (int, float)):
            lines.append(f"{key} = {value}")
        else:
            escaped = str(value).replace('"', '\\"')
            lines.append(f'{key} = "{escaped}"')
    lines.append("")
    quotes_path.write_text(existing + "\n".join(lines), encoding="utf-8")
    return quotes_path


def _verify_smtp_login(cfg: dict[str, Any]) -> None:
    """Verify SMTP credentials against the configured mail server before saving."""
    host = str(cfg.get("smtp_host", "")).strip()
    if not host:
        raise ValueError("Unsupported custom domain: please configure mail server host via CLI connect.")
    port = int(cfg["smtp_port"])
    ctx = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=15) as server:
                server.login(cfg["email"], cfg["password"])
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.starttls(context=ctx)
                server.login(cfg["email"], cfg["password"])
    except smtplib.SMTPAuthenticationError as exc:
        raise ValueError(
            "Sign-in was rejected. Turn on 2-Step Verification on that email account first, then create and paste a "
            "16-character App Passcode (or use More options -> Open in Gmail Web to send without a passcode)."
        ) from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise ValueError(f"Could not connect to {host}: {exc}") from exc


def _send_email(cfg: dict[str, Any], draft: dict[str, Any]) -> str:
    recipient = str(draft.get("to_email", "")).strip()
    if not recipient:
        raise ValueError(f"Missing dealer email address for {draft.get('listing_id')}")
    msg = EmailMessage()
    msg["From"] = cfg["email"]
    msg["To"] = recipient
    msg["Subject"] = draft["subject"]
    reply_msg_id = str(draft.get("reply_to_message_id", "")).strip()
    if reply_msg_id:
        msg["In-Reply-To"] = reply_msg_id
        msg["References"] = reply_msg_id
    msg.set_content(draft["body"])
    msg_id = email.utils.make_msgid(domain=cfg["email"].split("@")[-1])
    msg["Message-ID"] = msg_id

    ctx = ssl.create_default_context()
    port = int(cfg["smtp_port"])
    if port == 465:
        with smtplib.SMTP_SSL(cfg["smtp_host"], port, context=ctx) as server:
            server.login(cfg["email"], cfg["password"])
            server.send_message(msg)
    else:
        with smtplib.SMTP(cfg["smtp_host"], port) as server:
            server.starttls(context=ctx)
            server.login(cfg["email"], cfg["password"])
            server.send_message(msg)
    return msg_id


def _cmd_connect(args: argparse.Namespace) -> int:
    sys.stdout.write(
        "Tip: Use a dedicated car-shopping email account so dealers never spam your main inbox "
        "and this tool never has access to your primary personal email.\n"
    )
    if args.open_signup:
        webbrowser.open("https://accounts.google.com/SignUp")
    addr = args.email or input("Your dedicated car-shopping email address: ").strip()
    provider = args.provider or infer_provider(addr)
    defaults = PROVIDER_SETTINGS.get(provider, {})
    secret = args.password or getpass.getpass("App password (saved only locally, never committed to git): ")
    cfg = {
        "email": addr,
        "provider": provider,
        "password": secret,
        "smtp_host": args.smtp_host or defaults.get("smtp_host", ""),
        "smtp_port": int(args.smtp_port or defaults.get("smtp_port", 465)),
        "imap_host": args.imap_host or defaults.get("imap_host", ""),
        "imap_port": int(args.imap_port or defaults.get("imap_port", 993)),
    }
    out_path = mail_config_path(args.profile_dir)
    out_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    sys.stdout.write(f"Saved local email connection for {addr} ({provider}) at {out_path}\n")
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    drafts = load_drafts(args.drafts_dir)
    for idx, (path, draft) in enumerate(drafts, start=1):
        status = draft.get("status", "draft").upper()
        recip = draft.get("to_email") or "<no email yet>"
        sys.stdout.write(f"#{idx} [{status}] {draft['dealer_name']} ({recip}) | {draft['subject']} | {path.name}\n")
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    drafts = load_drafts(args.drafts_dir)
    _, draft = drafts[args.index - 1]
    sys.stdout.write(f"To: {draft.get('to_email') or '<missing>'}\nSubject: {draft['subject']}\n\n{draft['body']}\n")
    return 0


def _cmd_edit(args: argparse.Namespace) -> int:
    drafts = load_drafts(args.drafts_dir)
    path, draft = drafts[args.index - 1]
    if args.to is not None:
        draft["to_email"] = args.to
    if args.subject is not None:
        draft["subject"] = args.subject
    if args.body is not None:
        draft["body"] = args.body
    save_draft(path, draft)
    sys.stdout.write(f"Updated draft #{args.index} ({path.name}).\n")
    return 0


def _cmd_send(args: argparse.Namespace) -> int:
    drafts = load_drafts(args.drafts_dir)
    indices = list(range(1, len(drafts) + 1)) if args.approve_all else (args.pick or [])
    if not indices:
        sys.stdout.write("No drafts selected. Pass --pick <numbers> or --approve-all.\n")
        return 1

    confirmed: list[int] = []
    for idx in indices:
        _, draft = drafts[idx - 1]
        if draft.get("status") == "sent":
            sys.stdout.write(f"Skipping #{idx}: already sent.\n")
            continue
        if not args.yes and not args.approve_all:
            reply = input(f"Send #{idx} to {draft.get('to_email')} ({draft['subject']})? [y/N]: ").strip().lower()
            if reply not in ("y", "yes"):
                sys.stdout.write(f"Skipped #{idx}.\n")
                continue
        confirmed.append(idx)

    if not confirmed:
        return 0
    sent_entries = _send_selected_drafts(args.profile_dir, args.drafts_dir, confirmed)
    for entry in sent_entries:
        sys.stdout.write(f"Sent {entry['listing_id']} to {entry['to_email']}.\n")
    return 0


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    chunks = []
    for raw_part, charset in email.header.decode_header(value):
        if isinstance(raw_part, bytes):
            chunks.append(raw_part.decode(charset or "utf-8", errors="replace"))
        else:
            chunks.append(str(raw_part))
    return "".join(chunks).strip()


def _html_to_text(raw_html: str) -> str:
    cleaned = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<(?:br|/p|/div|/li|/tr|h[1-6])\b[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n\s*\n+", "\n\n", cleaned)
    return cleaned.strip()


def _extract_plain_body(raw_msg: email.message.Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    for part in (raw_msg.walk() if raw_msg.is_multipart() else [raw_msg]):
        ctype = part.get_content_type()
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            continue
        decoded = payload.decode(part.get_content_charset() or "utf-8", errors="replace").strip()
        if ctype == "text/plain" and decoded:
            plain_parts.append(decoded)
        elif ctype == "text/html" and decoded:
            html_parts.append(decoded)
    if plain_parts:
        return "\n".join(plain_parts).strip()
    if html_parts:
        return _html_to_text("\n".join(html_parts))
    return ""


def _default_drafts_dir(profile_dir: Path) -> Path:
    return profile_dir.parent.parent / "out" / profile_dir.name / "outreach_drafts"


def _load_quotes_toml(profile_dir: Path) -> list[dict[str, Any]]:
    quotes_path = profile_dir / "quotes.toml"
    if not quotes_path.exists():
        return []
    with quotes_path.open("rb") as fh:
        return list(tomllib.load(fh).get("quotes", []))


def build_negotiation_state(profile_dir: Path, drafts_dir: Path | None = None) -> dict[str, Any]:
    """Summarize dealer reply progress, lowest competing OTD quote, and anti-rush wait advice."""
    resolved_drafts = drafts_dir or _default_drafts_dir(profile_dir)
    draft_items = [d for _, d in load_drafts(resolved_drafts)] if resolved_drafts.exists() else []
    quotes = _load_quotes_toml(profile_dir)

    contacted = [d for d in draft_items if d.get("status") == "sent" or d.get("last_reply")]
    replied = [d for d in draft_items if d.get("last_reply")]
    written_quotes = [q for q in quotes if q.get("quoted_otd_usd") or q.get("quoted_selling_price_usd")]

    best_quote: dict[str, Any] | None = None
    otd_quotes = [q for q in quotes if float(q.get("quoted_otd_usd") or 0.0) > 0.0]
    if otd_quotes:
        best_quote = min(otd_quotes, key=lambda q: float(q["quoted_otd_usd"]))

    best_quoted_otd = float(best_quote["quoted_otd_usd"]) if best_quote else None
    best_quoted_dealer = ""
    if best_quote:
        matched_d = next((d for d in draft_items if d.get("listing_id") == best_quote.get("listing_id")), None)
        best_quoted_dealer = str((matched_d or {}).get("dealer_name") or best_quote.get("listing_id") or "")

    best_market_otd = min(
        (float(d.get("target_otd_usd") or d.get("asking_otd_usd") or 0.0) for d in draft_items if float(d.get("asking_otd_usd") or 0.0) > 0.0),
        default=None,
    )
    awaiting = max(0, len(contacted) - len(replied))
    wait_recommended = bool(contacted and (awaiting > 0 or len(written_quotes) < 2))
    if not contacted:
        advice = "Send initial quote requests first, then check replies once dealers respond."
    elif not replied:
        advice = f"Waiting on replies from all {len(contacted)} contacted dealer(s). Avoid immediate follow-ups yet."
    elif len(written_quotes) == 0:
        advice = (
            f"{len(replied)} of {len(contacted)} dealer(s) replied without written OTD numbers yet "
            f"({awaiting} still pending). Ask non-numeric replies to keep quotes over email, and wait for "
            f"written OTD totals before sending competitive counter-offers."
        )
    elif awaiting > 0:
        advice = (
            f"Best written quote so far is ${best_quoted_otd:,.0f} OTD ({best_quoted_dealer}), with "
            f"{awaiting} dealer(s) still pending. Wait for the remaining initial quotes before sending final counters."
        )
    else:
        advice = f"All {len(contacted)} dealer(s) accounted for. Best written quote is ${best_quoted_otd:,.0f} OTD ({best_quoted_dealer}); ready to counter higher quotes."

    return {
        "total_drafts": len(draft_items),
        "contacted_count": len(contacted),
        "replied_count": len(replied),
        "written_quotes_count": len(written_quotes),
        "awaiting_reply_count": awaiting,
        "best_quoted_otd_usd": best_quoted_otd,
        "best_quoted_dealer": best_quoted_dealer,
        "best_market_otd_usd": best_market_otd,
        "wait_recommended": wait_recommended,
        "advice": advice,
    }


def _match_mail_to_drafts(
    draft_entries: list[tuple[Path, dict[str, Any]]],
    from_hdr: str,
    reply_to_hdr: str,
    subject: str,
    body: str,
) -> tuple[Path, dict[str, Any]] | None:
    haystack = f"{from_hdr}\n{reply_to_hdr}\n{subject}\n{body}".lower()
    _, reply_addr = email.utils.parseaddr(reply_to_hdr or from_hdr)
    _, from_addr = email.utils.parseaddr(from_hdr)
    sender_addr = (reply_addr or from_addr).strip().lower()
    sender_domain = sender_addr.split("@")[-1] if "@" in sender_addr else ""
    if sender_domain in ("accounts.google.com", "google.com"):
        return None

    for path, draft in draft_entries:
        vins = [str(v).strip().lower() for v in draft.get("vins", []) if str(v).strip()]
        if draft.get("vin"):
            vins.extend(part.strip().lower() for part in str(draft["vin"]).split(",") if part.strip())
        if any(len(v) == 17 and v in haystack for v in vins):
            return path, draft

    for path, draft in draft_entries:
        to_email = str(draft.get("to_email", "")).strip().lower()
        if to_email and sender_addr and (to_email == sender_addr or to_email.split("@")[-1] == sender_domain):
            return path, draft
        url_host = urllib.parse.urlparse(str(draft.get("dealer_contact_url") or draft.get("listing_url") or "")).netloc.lower()
        url_core = url_host.replace("www.", "").split(".")[0]
        if url_core and len(url_core) >= 5 and url_core in haystack:
            return path, draft
        dealer_name = str(draft.get("dealer_name", "")).strip().lower()
        dealer_short = dealer_name.split("(")[0].strip()
        if dealer_short and len(dealer_short) >= 6 and dealer_short in f"{from_hdr}\n{subject}\n{body}".lower():
            return path, draft
    return None


def sync_inbox_replies(profile_dir: Path, drafts_dir: Path | None = None) -> dict[str, Any]:
    """Fetch recent inbox emails, parse OTD numbers/replies, update drafts + quotes.toml, and summarize leverage."""
    cfg_path = mail_config_path(profile_dir)
    if not cfg_path.exists():
        raise ValueError("No dedicated car-shopping email account is connected yet.")
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not cfg.get("imap_host") or not cfg.get("email") or not cfg.get("password"):
        raise ValueError("Saved email settings are missing login details. Reconnect your car-shopping email first.")

    resolved_drafts = drafts_dir or _default_drafts_dir(profile_dir)
    draft_entries = load_drafts(resolved_drafts) if resolved_drafts.exists() else []
    sent_log = profile_dir / "sent_log.local.json"
    sent_items: list[dict[str, Any]] = json.loads(sent_log.read_text(encoding="utf-8")) if sent_log.exists() else []
    if not draft_entries and not sent_items:
        return {"matched": 0, "quotes_logged": 0, "drafts": [], "negotiation": build_negotiation_state(profile_dir, resolved_drafts)}

    ctx = ssl.create_default_context()
    new_replies = 0
    quotes_logged = 0
    with imaplib.IMAP4_SSL(cfg["imap_host"], int(cfg["imap_port"]), ssl_context=ctx) as mailbox:
        mailbox.login(cfg["email"], cfg["password"])
        mailbox.select("INBOX")
        _, msg_nums = mailbox.search(None, "ALL")
        recent_ids = (msg_nums[0].split())[-50:]
        for num in recent_ids:
            _, data_parts = mailbox.fetch(num, "(RFC822)")
            if not data_parts or not isinstance(data_parts[0], tuple):
                continue
            parsed_mail = email.message_from_bytes(data_parts[0][1])
            from_hdr = _decode_mime_header(parsed_mail.get("From"))
            reply_to_hdr = _decode_mime_header(parsed_mail.get("Reply-To"))
            subj = _decode_mime_header(parsed_mail.get("Subject"))
            date_hdr = _decode_mime_header(parsed_mail.get("Date"))
            msg_id = str(parsed_mail.get("Message-ID") or f"{date_hdr}|{subj}").strip()
            body = _extract_plain_body(parsed_mail)
            if not body:
                continue

            matched = _match_mail_to_drafts(draft_entries, from_hdr, reply_to_hdr, subj, body)
            parsed_quote = parse_dealer_reply(body)
            target_lid = ""
            if matched is not None:
                d_path, draft = matched
                target_lid = str(draft["listing_id"])
                history = list(draft.get("reply_history") or [])
                if not any(item.get("message_id") == msg_id for item in history):
                    _, reply_addr = email.utils.parseaddr(reply_to_hdr or from_hdr)
                    snippet_lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
                    entry = {
                        "message_id": msg_id,
                        "date": date_hdr,
                        "from": from_hdr,
                        "reply_to": reply_addr,
                        "subject": subj,
                        "snippet": "\n".join(snippet_lines[:8])[:650],
                        "reply_kind": parsed_quote["reply_kind"],
                        "quoted_otd_usd": parsed_quote["quoted_otd_usd"],
                        "quoted_selling_price_usd": parsed_quote["quoted_selling_price_usd"],
                        "doc_fee_usd": parsed_quote["doc_fee_usd"],
                        "addons_usd": parsed_quote["addons_usd"],
                        "vin": parsed_quote["vin"],
                    }
                    history.append(entry)
                    draft["reply_history"] = history
                    draft["last_reply"] = entry
                    draft["reply_to_message_id"] = msg_id
                    if reply_addr and not str(draft.get("to_email", "")).strip() and "no-reply" not in reply_addr.lower() and "noreply" not in reply_addr.lower():
                        draft["to_email"] = reply_addr
                    save_draft(d_path, draft)
                    new_replies += 1
            else:
                for sent in sent_items:
                    vin = str(sent.get("vin", "")).strip()
                    if (vin and vin in (subj + body)) or (sent.get("subject") and sent["subject"] in subj):
                        target_lid = str(sent["listing_id"])
                        break

            if target_lid and (parsed_quote["quoted_otd_usd"] or parsed_quote["quoted_selling_price_usd"]):
                append_quote_toml(
                    profile_dir,
                    {
                        "listing_id": target_lid,
                        "quoted_selling_price_usd": parsed_quote["quoted_selling_price_usd"],
                        "quoted_otd_usd": parsed_quote["quoted_otd_usd"],
                        "rebates_included_usd": parsed_quote["rebates_included_usd"],
                        "addons_usd": parsed_quote["addons_usd"] or 0.0,
                        "doc_fee_usd": parsed_quote["doc_fee_usd"],
                        "retrieved": datetime.now(UTC).date().isoformat(),
                    },
                )
                quotes_logged += 1

    refreshed = [d for _, d in load_drafts(resolved_drafts)] if resolved_drafts.exists() else []
    negotiation = build_negotiation_state(profile_dir, resolved_drafts)
    return {
        "matched": new_replies,
        "quotes_logged": quotes_logged,
        "drafts": refreshed,
        "negotiation": negotiation,
    }


def compose_followup_draft(
    profile_dir: Path,
    draft: dict[str, Any],
    all_drafts: list[dict[str, Any]],
) -> tuple[str, str, str]:
    """Build a competitive Round 2 counter-offer or email-only OTD follow-up from live quotes/benchmarks."""
    contact = load_contact_profile(profile_dir)
    full_name = f"{contact.get('first_name', '')} {contact.get('last_name', '')}".strip() or "[Your Name]"
    signoff_phone = "" if contact.get("omit_phone_in_text") else str(contact.get("phone", "")).strip()
    signoff = f"Best,\n{full_name}" + (f"\n{signoff_phone}" if signoff_phone else "")

    quotes = _load_quotes_toml(profile_dir)
    dealer_name = str(draft.get("dealer_name") or "Sales Team")
    last_reply = draft.get("last_reply") or {}
    reply_kind = str(last_reply.get("reply_kind", ""))
    reply_subj = str(last_reply.get("subject") or draft.get("subject") or "OTD Quote Follow-Up")
    subj = reply_subj if reply_subj.lower().startswith("re:") else f"Re: {reply_subj}"

    other_otds = [
        float(q["quoted_otd_usd"])
        for q in quotes
        if q.get("listing_id") != draft.get("listing_id") and float(q.get("quoted_otd_usd") or 0.0) > 0.0
    ]
    competing_otd = min(other_otds) if other_otds else None
    target_otd = float(draft.get("target_otd_usd") or 0.0)
    benchmark_otd = float(draft.get("benchmark_otd_usd") or 0.0)

    if reply_kind == "phone_deflection":
        body = (
            f"Hi {dealer_name} Team,\n\n"
            f"Thank you for confirming receipt of my inquiry. I am keeping all quote comparisons in writing over email "
            f"while gathering itemized breakdowns from several dealerships this week.\n\n"
            f"Please send the itemized Out-The-Door breakdown here by email (selling price before rebates, rebates/APR "
            f"options, doc fee, confirming $0 dealer add-ons, and tax/title for ZIP {contact.get('home_zip') or '98029'}). "
            f"Once I review the numbers across dealers, I will follow up directly with the winning store.\n\n"
            f"{signoff}\n"
        )
        return subj, body, "email_only_followup"

    if competing_otd:
        anchor_text = (
            f"I currently have a competing written quote at ${competing_otd:,.0f} OTD on a comparable vehicle and am "
            f"ready to put down a deposit on the strongest offer."
        )
        ask_price = min(target_otd, competing_otd) if target_otd > 0 else competing_otd
        goal_line = f"If you can match or beat ${ask_price:,.0f} OTD with $0 dealer add-ons, I would love to finalize with you."
        strategy = "round2_counter"
    elif target_otd > 0 and benchmark_otd > 0 and float(draft.get("asking_otd_usd") or 0.0) - benchmark_otd >= 2500.0:
        anchor_text = (
            f"I am actively weighing lower-priced competing hybrid options around ${benchmark_otd:,.0f} OTD."
        )
        goal_line = f"Can your team tighten selling price toward ${target_otd:,.0f} OTD with $0 optional add-ons to keep this vehicle in the running?"
        strategy = "conquest_anchor"
    else:
        offer_line = f"around ${target_otd:,.0f} OTD" if target_otd > 0 else "with your sharpest selling price"
        anchor_text = "I am wrapping up comparisons across written dealership quotes this week."
        goal_line = f"If you can put together your strongest written OTD breakdown ({offer_line}, $0 optional add-ons), let me know so I can compare it directly."
        strategy = "round2_counter"

    body = (
        f"Hi {dealer_name} Team,\n\n"
        f"Thanks for the update on {draft.get('vehicle_label') or 'this vehicle'}. {anchor_text} {goal_line}\n\n"
        f"{signoff}\n"
    )
    return subj, body, strategy


def _cmd_check_replies(args: argparse.Namespace) -> int:
    drafts_dir = getattr(args, "drafts_dir", None) or _default_drafts_dir(args.profile_dir)
    summary = sync_inbox_replies(args.profile_dir, drafts_dir)
    neg = summary["negotiation"]
    sys.stdout.write(
        f"Checked inbox. Matched {summary['matched']} new dealer email(s), logged {summary['quotes_logged']} written quote(s). "
        f"{neg['advice']}\n"
    )
    return 0


@lru_cache(maxsize=8)
def _load_ui_asset(filename: str) -> bytes:
    asset_path = Path(__file__).resolve().parent / filename
    return asset_path.read_bytes()


def _safe_account_summary(profile_dir: Path) -> dict[str, Any]:
    cfg_path = mail_config_path(profile_dir)
    if not cfg_path.exists():
        return {"connected": False, "email": "", "provider": ""}
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    addr = str(cfg.get("email", "")).strip()
    return {"connected": bool(addr and cfg.get("password")), "email": addr, "provider": str(cfg.get("provider", ""))}


def _launch_app_window(url: str) -> None:
    browser_exe = find_chromium_executable()
    if browser_exe:
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.Popen([browser_exe, f"--app={url}", "--window-size=1040,780"], **kwargs)
        return
    webbrowser.open(url)


def _consolidate_outbound_payload(group: list[tuple[Path, dict[str, Any]]]) -> dict[str, Any]:
    """Merge multiple drafts addressed to the same recipient email into one combined message."""
    if len(group) == 1:
        return dict(group[0][1])
    lead = group[0][1]
    vins = [str(item.get("vin", "")).strip() for _, item in group if str(item.get("vin", "")).strip()]
    dealer = lead.get("dealer_name", "Internet Sales Team")
    subject = f"OTD Quote Request: {len(group)} Vehicles" + (f" ({', '.join(vins)})" if vins else "")
    sections = [
        f"Hello {dealer} Internet Sales Team,\n\nI am requesting Out-The-Door (OTD) quotes on {len(group)} vehicles together:\n"
    ]
    for idx, (_, item) in enumerate(group, start=1):
        sections.append(f"--- Vehicle {idx}: {item.get('vehicle_label') or item.get('subject')} ---\n{item['body'].strip()}")
    return {
        "listing_id": lead.get("listing_id", ""),
        "to_email": lead.get("to_email", ""),
        "subject": subject,
        "body": "\n\n".join(sections) + "\n",
    }


def _send_selected_drafts(profile_dir: Path, drafts_dir: Path, indices: list[int]) -> list[dict[str, Any]]:
    cfg = json.loads(mail_config_path(profile_dir).read_text(encoding="utf-8"))
    drafts = load_drafts(drafts_dir)
    sent_log = profile_dir / "sent_log.local.json"
    history: list[dict[str, Any]] = json.loads(sent_log.read_text(encoding="utf-8")) if sent_log.exists() else []
    by_recipient: dict[str, list[tuple[Path, dict[str, Any]]]] = {}
    for idx in indices:
        path, draft = drafts[idx - 1]
        if draft.get("status") == "sent":
            continue
        recip_key = str(draft.get("to_email", "")).strip().lower() or f"__missing_{idx}"
        by_recipient.setdefault(recip_key, []).append((path, draft))

    newly_sent: list[dict[str, Any]] = []
    for group in by_recipient.values():
        outbound = _consolidate_outbound_payload(group)
        msg_id = _send_email(cfg, outbound)
        now = datetime.now(UTC).isoformat()
        for path, draft in group:
            draft["status"] = "sent"
            draft["approved"] = False
            draft["sent_at"] = now
            draft["message_id"] = msg_id
            save_draft(path, draft)
            entry = {
                "listing_id": draft["listing_id"],
                "vin": draft.get("vin", ""),
                "to_email": draft["to_email"],
                "subject": outbound["subject"],
                "sent_at": now,
            }
            history.append(entry)
            newly_sent.append(entry)
    sent_log.write_text(json.dumps(history, indent=2), encoding="utf-8")
    return newly_sent


def _queue_snapshot(queue_state: dict[str, Any]) -> dict[str, Any]:
    """Serialize current active/queued background form submissions safely."""
    active = queue_state.get("active")
    active_info = None
    if isinstance(active, dict):
        elapsed = round(max(0.0, time.monotonic() - float(active["started_at"])), 1)
        active_info = {
            "listing_id": active["listing_id"],
            "rank": active.get("rank"),
            "dealer_name": active["dealer_name"],
            "index": active["index"],
            "elapsed_seconds": elapsed,
            "stalled": elapsed >= 25.0,
        }
    queued_list = [
        {
            "listing_id": item["listing_id"],
            "rank": item.get("rank"),
            "dealer_name": item["dealer_name"],
            "index": item["index"],
            "form_url": item["form_url"],
        }
        for item in queue_state.get("jobs", [])
    ]
    return {
        "running": bool(active_info or queued_list),
        "active": active_info,
        "queued": queued_list,
        "results": dict(queue_state.get("results", {})),
    }


def _cancel_queue_jobs(
    queue_state: dict[str, Any],
    drafts_dir: Path,
    target_listing_id: str = "all",
    mark_skipped: bool = False,
) -> int:
    """Cancel one or all active/queued submissions and optionally mark skipped on disk."""
    cancelled_ids: list[str] = []
    remaining: list[dict[str, Any]] = []
    for job in queue_state["jobs"]:
        if target_listing_id == "all" or job["listing_id"] == target_listing_id:
            job["cancel_event"].set()
            cancelled_ids.append(job["listing_id"])
            queue_state["results"][job["listing_id"]] = {
                "status": "cancelled",
                "submitted": False,
                "has_captcha": False,
                "timed_out": False,
                "cancelled": True,
                "message": f"Cancelled queued submission for {job['dealer_name']}.",
            }
        else:
            remaining.append(job)
    queue_state["jobs"] = remaining

    active = queue_state.get("active")
    if isinstance(active, dict) and (target_listing_id == "all" or active["listing_id"] == target_listing_id):
        active["cancel_event"].set()
        if active["listing_id"] not in cancelled_ids:
            cancelled_ids.append(active["listing_id"])

    if mark_skipped and cancelled_ids:
        for path, draft in load_drafts(drafts_dir):
            if draft.get("listing_id") in cancelled_ids and draft.get("status") != "sent":
                draft["status"] = "skipped"
                draft["approved"] = False
                save_draft(path, draft)
    return len(cancelled_ids)


def _create_review_server(profile_dir: Path, drafts_dir: Path) -> tuple[ThreadingHTTPServer, dict[str, Any]]:
    queue_state: dict[str, Any] = {
        "jobs": [],
        "active": None,
        "results": {},
        "wakeup": threading.Event(),
        "stop_worker": threading.Event(),
    }
    state: dict[str, Any] = {
        "done_event": threading.Event(),
        "action": "done",
        "seen_client": False,
        "active_streams": 0,
        "last_ping": time.monotonic(),
        "closing": False,
        "continue_in_background": False,
        "window_closed_only": False,
        "queue_state": queue_state,
    }
    lock = threading.Lock()

    def _run_queue_worker() -> None:
        while not queue_state["stop_worker"].is_set():
            with lock:
                next_job = queue_state["jobs"].pop(0) if queue_state["jobs"] else None
                if next_job is not None:
                    if next_job["cancel_event"].is_set():
                        next_job = None
                    else:
                        next_job["started_at"] = time.monotonic()
                        queue_state["active"] = next_job
            if next_job is None:
                if state["continue_in_background"]:
                    with lock:
                        if not queue_state["active"] and not queue_state["jobs"]:
                            state["done_event"].set()
                queue_state["wakeup"].wait(timeout=0.4)
                queue_state["wakeup"].clear()
                continue

            listing_id = next_job["listing_id"]
            with lock:
                drafts = load_drafts(drafts_dir)
                contact = load_contact_profile(profile_dir)
                match = next(((p, d) for p, d in drafts if d.get("listing_id") == listing_id), None)

            if match is None:
                res = {"ok": False, "submitted": False, "has_captcha": False, "timed_out": False, "cancelled": False, "message": "Draft not found."}
            else:
                _draft_path, draft = match
                res = fill_contact_form_in_browser(
                    next_job["form_url"],
                    draft,
                    contact,
                    find_chromium_executable(),
                    submit=True,
                    consent_acknowledged=bool(next_job.get("consent_acknowledged", False)),
                    cancel_event=next_job["cancel_event"],
                    max_duration_s=42.0,
                )
                if res.get("submitted") and not next_job["cancel_event"].is_set():
                    with lock:
                        latest = load_drafts(drafts_dir)
                        cur_match = next(((p, d) for p, d in latest if d.get("listing_id") == listing_id), None)
                        if cur_match is not None:
                            c_path, c_draft = cur_match
                            c_draft["status"] = "sent"
                            c_draft["approved"] = True
                            c_draft["sent_at"] = datetime.now(UTC).isoformat()
                            save_draft(c_path, c_draft)
                            sent_log = profile_dir / "sent_log.local.json"
                            history = json.loads(sent_log.read_text(encoding="utf-8")) if sent_log.exists() else []
                            if not any(x.get("listing_id") == listing_id for x in history):
                                history.append(
                                    {
                                        "listing_id": listing_id,
                                        "vin": c_draft.get("vin", ""),
                                        "to_email": c_draft.get("to_email", ""),
                                        "subject": c_draft.get("subject", ""),
                                        "sent_at": c_draft["sent_at"],
                                    }
                                )
                                sent_log.write_text(json.dumps(history, indent=2), encoding="utf-8")

            with lock:
                queue_state["results"][listing_id] = {
                    "status": (
                        "cancelled"
                        if res.get("cancelled")
                        else "sent"
                        if res.get("submitted")
                        else "captcha"
                        if res.get("has_captcha")
                        else "timeout"
                        if res.get("timed_out")
                        else "failed"
                    ),
                    "submitted": bool(res.get("submitted")),
                    "has_captcha": bool(res.get("has_captcha")),
                    "timed_out": bool(res.get("timed_out")),
                    "cancelled": bool(res.get("cancelled")),
                    "message": str(res.get("message", "")),
                    "finished_at": time.time(),
                }
                queue_state["active"] = None
                if state["continue_in_background"] and not queue_state["jobs"]:
                    state["done_event"].set()

    worker = threading.Thread(target=_run_queue_worker, daemon=True)
    worker.start()

    class ReviewHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            self._send_bytes(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            route = self.path.split("?")[0]
            if route == "/":
                with lock:
                    drafts = [item[1] for item in load_drafts(drafts_dir)]
                    account = _safe_account_summary(profile_dir)
                    contact = load_contact_profile(profile_dir)
                    queue = _queue_snapshot(queue_state)
                    negotiation = build_negotiation_state(profile_dir, drafts_dir)
                initial_json = json.dumps(
                    {"account": account, "contact": contact, "drafts": drafts, "queue": queue, "negotiation": negotiation}
                ).replace("</", "<\\/")
                html_bytes = _load_ui_asset("outreach_ui.html").decode("utf-8").replace(
                    '<script id="initial-state" type="application/json">{}</script>',
                    f'<script id="initial-state" type="application/json">{initial_json}</script>',
                )
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html_bytes.encode("utf-8"))
                return
            if route == "/theme.css":
                self._send_bytes(HTTPStatus.OK, "text/css; charset=utf-8", _load_ui_asset("theme.css"))
                return
            if route == "/outreach_ui.css":
                self._send_bytes(HTTPStatus.OK, "text/css; charset=utf-8", _load_ui_asset("outreach_ui.css"))
                return
            if route == "/outreach_ui.js":
                self._send_bytes(HTTPStatus.OK, "application/javascript; charset=utf-8", _load_ui_asset("outreach_ui.js"))
                return
            if route == "/api/events":
                state["seen_client"] = True
                with lock:
                    state["active_streams"] = int(state["active_streams"]) + 1
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    while not state["done_event"].wait(timeout=1.0):
                        if state["window_closed_only"]:
                            break
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                    self.wfile.write(b"event: close\ndata: 1\n\n")
                    self.wfile.flush()
                except OSError:
                    state["last_ping"] = time.monotonic()
                finally:
                    with lock:
                        state["active_streams"] = max(0, int(state["active_streams"]) - 1)
                    state["last_ping"] = time.monotonic()
                return
            if route == "/api/ping":
                state["seen_client"] = True
                state["last_ping"] = time.monotonic()
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "closing": bool(state["closing"] or state["window_closed_only"])},
                )
                return
            if route == "/api/state":
                state["seen_client"] = True
                state["last_ping"] = time.monotonic()
                with lock:
                    drafts = [item[1] for item in load_drafts(drafts_dir)]
                    account = _safe_account_summary(profile_dir)
                    contact = load_contact_profile(profile_dir)
                    queue = _queue_snapshot(queue_state)
                    negotiation = build_negotiation_state(profile_dir, drafts_dir)
                self._send_json(
                    HTTPStatus.OK,
                    {"account": account, "contact": contact, "drafts": drafts, "queue": queue, "negotiation": negotiation},
                )
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown route."})

        def do_POST(self) -> None:
            route = self.path.split("?")[0]
            state["last_ping"] = time.monotonic()
            try:
                body = self._read_json()
                if route == "/api/open-url":
                    target_url = str(body.get("url", "")).strip()
                    if not target_url.startswith("https://"):
                        raise ValueError("Only https URLs may be opened.")
                    webbrowser.open(target_url)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if route == "/api/account/connect":
                    addr = str(body.get("email", "")).strip()
                    secret = str(body.get("password", ""))
                    if "@" not in addr or not secret:
                        raise ValueError("Please enter both an email address and password.")
                    provider = infer_provider(addr)
                    defaults = PROVIDER_SETTINGS.get(provider, {})
                    cfg = {
                        "email": addr,
                        "provider": provider,
                        "password": secret,
                        "smtp_host": defaults.get("smtp_host", ""),
                        "smtp_port": int(defaults.get("smtp_port", 465)),
                        "imap_host": defaults.get("imap_host", ""),
                        "imap_port": int(defaults.get("imap_port", 993)),
                    }
                    _verify_smtp_login(cfg)
                    mail_config_path(profile_dir).write_text(json.dumps(cfg, indent=2), encoding="utf-8")
                    self._send_json(HTTPStatus.OK, {"account": _safe_account_summary(profile_dir)})
                    return

                if route == "/api/draft/update":
                    with lock:
                        drafts = load_drafts(drafts_dir)
                        idx = int(body["index"])
                        path, draft = drafts[idx]
                        expected_lid = str(body.get("listing_id", "")).strip()
                        if expected_lid and expected_lid != str(draft.get("listing_id", "")).strip():
                            raise ValueError("Draft selection changed; skipped saving onto wrong dealer.")
                        for key in ("to_email", "subject", "body", "ai_revision_note", "status"):
                            if key in body:
                                draft[key] = body[key]
                        if "approved" in body:
                            draft["approved"] = bool(body["approved"])
                        save_draft(path, draft)
                        if draft.get("status") == "skipped" and draft.get("listing_id"):
                            _cancel_queue_jobs(
                                queue_state,
                                drafts_dir,
                                target_listing_id=str(draft["listing_id"]),
                                mark_skipped=False,
                            )
                        queue = _queue_snapshot(queue_state)
                    self._send_json(HTTPStatus.OK, {"draft": draft, "queue": queue})
                    return

                if route == "/api/contact/update":
                    with lock:
                        contact, updated_drafts = save_contact_profile(profile_dir, drafts_dir, body)
                    self._send_json(HTTPStatus.OK, {"contact": contact, "drafts": updated_drafts})
                    return

                if route == "/api/replies/check":
                    res = sync_inbox_replies(profile_dir, drafts_dir)
                    neg = res["negotiation"]
                    msg = f"Inbox checked: {res['matched']} new dealer reply(s), {res['quotes_logged']} written quote(s) saved. {neg['advice']}"
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "drafts": res["drafts"],
                            "negotiation": neg,
                            "matched": res["matched"],
                            "quotes_logged": res["quotes_logged"],
                            "message": msg,
                        },
                    )
                    return

                if route == "/api/draft/compose-followup":
                    with lock:
                        drafts = load_drafts(drafts_dir)
                        idx = int(body["index"])
                        d_path, draft = drafts[idx]
                        all_drafts = [item[1] for item in drafts]
                        subj, next_body, strategy = compose_followup_draft(profile_dir, draft, all_drafts)
                        draft["subject"] = subj
                        draft["body"] = next_body
                        draft["strategy"] = strategy
                        draft["status"] = "draft"
                        draft["approved"] = False
                        save_draft(d_path, draft)
                        neg = build_negotiation_state(profile_dir, drafts_dir)
                    self._send_json(HTTPStatus.OK, {"draft": draft, "negotiation": neg})
                    return

                if route == "/api/form/inspect":
                    with lock:
                        drafts = load_drafts(drafts_dir)
                        idx = int(body["index"])
                        _, draft = drafts[idx]
                        contact = load_contact_profile(profile_dir)
                    preview = inspect_contact_form(draft, contact)
                    self._send_json(HTTPStatus.OK, {"form_preview": preview})
                    return

                if route == "/api/form/inspect-all":
                    with lock:
                        drafts = [item[1] for item in load_drafts(drafts_dir)]
                        contact = load_contact_profile(profile_dir)
                    batch = inspect_all_contact_forms(drafts, contact)
                    self._send_json(HTTPStatus.OK, batch)
                    return

                if route == "/api/form/queue":
                    with lock:
                        drafts = load_drafts(drafts_dir)
                        idx = int(body["index"])
                        draft_path, draft = drafts[idx]
                        listing_id = str(draft.get("listing_id", ""))
                        if not listing_id:
                            raise ValueError("Missing listing ID for form submission.")
                        target_url = str(body.get("form_url") or resolve_form_url(draft)).strip()
                        if not target_url.startswith("https://"):
                            raise ValueError("Only https dealer contact pages can be queued.")
                        already_active = isinstance(queue_state["active"], dict) and queue_state["active"]["listing_id"] == listing_id
                        already_queued = any(item["listing_id"] == listing_id for item in queue_state["jobs"])
                        if not already_active and not already_queued:
                            draft["approved"] = True
                            if draft.get("status") == "skipped":
                                draft["status"] = "draft"
                            save_draft(draft_path, draft)
                            queue_state["results"].pop(listing_id, None)
                            queue_state["jobs"].append(
                                {
                                    "listing_id": listing_id,
                                    "index": idx,
                                    "rank": draft.get("rank", idx + 1),
                                    "dealer_name": str(draft.get("dealer_name") or listing_id),
                                    "form_url": target_url,
                                    "consent_acknowledged": bool(body.get("consent_acknowledged", False)),
                                    "queued_at": time.monotonic(),
                                    "cancel_event": threading.Event(),
                                }
                            )
                            queue_state["wakeup"].set()
                        refreshed = [item[1] for item in load_drafts(drafts_dir)]
                        queue = _queue_snapshot(queue_state)
                    self._send_json(HTTPStatus.OK, {"ok": True, "queue": queue, "drafts": refreshed})
                    return

                if route == "/api/form/queue/cancel":
                    target_lid = str(body.get("listing_id", "all")).strip() or "all"
                    mark_skipped = bool(body.get("mark_skipped", False))
                    with lock:
                        cancelled_count = _cancel_queue_jobs(
                            queue_state,
                            drafts_dir,
                            target_listing_id=target_lid,
                            mark_skipped=mark_skipped,
                        )
                        refreshed = [item[1] for item in load_drafts(drafts_dir)]
                        queue = _queue_snapshot(queue_state)
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "cancelled": cancelled_count, "queue": queue, "drafts": refreshed},
                    )
                    return

                if route == "/api/form/fill":
                    with lock:
                        drafts = load_drafts(drafts_dir)
                        idx = int(body["index"])
                        draft_path, draft = drafts[idx]
                        contact = load_contact_profile(profile_dir)
                    target_url = str(body.get("form_url") or resolve_form_url(draft)).strip()
                    want_submit = bool(body.get("submit", False))
                    consent_ack = bool(body.get("consent_acknowledged", False))
                    result = fill_contact_form_in_browser(
                        target_url,
                        draft,
                        contact,
                        find_chromium_executable(),
                        submit=want_submit,
                        consent_acknowledged=consent_ack,
                    )
                    if result.get("submitted"):
                        with lock:
                            draft["status"] = "sent"
                            draft["approved"] = True
                            save_draft(draft_path, draft)
                    result["draft"] = draft
                    self._send_json(HTTPStatus.OK, result)
                    return

                if route == "/api/form/fill-approved":
                    with lock:
                        drafts = load_drafts(drafts_dir)
                        contact = load_contact_profile(profile_dir)
                    approved_forms = [
                        draft
                        for _, draft in drafts
                        if draft.get("approved") and draft.get("status") != "sent" and not str(draft.get("to_email", "")).strip()
                    ]
                    if not approved_forms:
                        raise ValueError("No approved contact-form dealers selected.")
                    browser_exe = find_chromium_executable()
                    filled_dealers = []
                    missing_notes = []
                    for form_draft in approved_forms:
                        target_url = resolve_form_url(form_draft)
                        if not target_url.startswith("https://"):
                            continue
                        res = fill_contact_form_in_browser(target_url, form_draft, contact, browser_exe)
                        filled_dealers.append(
                            f"{form_draft.get('dealer_name', 'Dealer')} ({len(res.get('filled_fields', []))} boxes)"
                        )
                        if res.get("missing_required"):
                            missing_notes.append(
                                f"{form_draft.get('dealer_name', 'Dealer')}: needs {', '.join(res['missing_required'])}"
                            )
                    msg = f"Opened and pre-filled {len(filled_dealers)} form(s): {', '.join(filled_dealers)}."
                    if missing_notes:
                        msg += f" Required fields still blank: {'; '.join(missing_notes)}."
                    self._send_json(HTTPStatus.OK, {"message": msg})
                    return

                if route == "/api/draft/approve-all":
                    with lock:
                        drafts = load_drafts(drafts_dir)
                        any_email = any(str(item.get("to_email", "")).strip() and item.get("status") != "sent" for _, item in drafts)
                        updated = []
                        for path, draft in drafts:
                            has_email = bool(str(draft.get("to_email", "")).strip())
                            if draft.get("status") != "sent" and (has_email or not any_email):
                                draft["approved"] = True
                                draft["status"] = "draft"
                                save_draft(path, draft)
                            updated.append(draft)
                    self._send_json(HTTPStatus.OK, {"drafts": updated})
                    return

                if route == "/api/send-approved":
                    with lock:
                        drafts = load_drafts(drafts_dir)
                        pick_indices = [
                            idx
                            for idx, (_, item) in enumerate(drafts, start=1)
                            if item.get("approved") and item.get("status") != "sent"
                        ]
                        if not pick_indices:
                            raise ValueError("No approved unsent drafts selected.")
                        sent_items = _send_selected_drafts(profile_dir, drafts_dir, pick_indices)
                        refreshed = [item[1] for item in load_drafts(drafts_dir)]
                    self._send_json(
                        HTTPStatus.OK,
                        {"drafts": refreshed, "message": f"Sent {len(sent_items)} approved email(s)."},
                    )
                    return

                if route in ("/api/finish", "/api/shutdown"):
                    bg_mode = str(body.get("background", "")).strip()
                    req_action = str(body.get("action", "done"))
                    with lock:
                        has_pending = bool(queue_state["active"] or queue_state["jobs"])
                        if has_pending and bg_mode == "continue" and route == "/api/finish":
                            state["continue_in_background"] = True
                            state["window_closed_only"] = True
                            state["action"] = "continued_in_background"
                            pending_count = len(queue_state["jobs"]) + (1 if queue_state["active"] else 0)
                            self._send_json(
                                HTTPStatus.OK,
                                {
                                    "ok": True,
                                    "closing_window": True,
                                    "message": f"Closing window cleanly while {pending_count} dealer form(s) finish submitting in the background.",
                                },
                            )
                            return
                        if has_pending:
                            _cancel_queue_jobs(queue_state, drafts_dir, target_listing_id="all", mark_skipped=False)
                        state["action"] = req_action
                        state["closing"] = True
                        state["done_event"].set()
                    self._send_json(HTTPStatus.OK, {"ok": True, "closing_window": True, "message": "Session finished."})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API action."})
            except (ValueError, KeyError, IndexError, OSError, smtplib.SMTPException) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    server = ThreadingHTTPServer(("127.0.0.1", 0), ReviewHandler)
    return server, state


def _cmd_review(args: argparse.Namespace) -> int:
    server, state = _create_review_server(args.profile_dir, args.drafts_dir)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    session_file = args.drafts_dir / ".ui_session.json"
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    try:
        if args.self_test:
            with urllib.request.urlopen(url, timeout=5) as resp_html:
                html_code = resp_html.status
            with urllib.request.urlopen(f"{url}api/state", timeout=5) as resp_state:
                state_payload = json.loads(resp_state.read().decode("utf-8"))
            sys.stdout.write(
                f"Self-test passed: HTTP {html_code}, drafts={len(state_payload.get('drafts', []))}\n"
            )
            return 0

        session_file.write_text(json.dumps({"port": port, "pid": os.getpid()}), encoding="utf-8")
        if not args.no_open:
            _launch_app_window(url)
        sys.stdout.write(f"Quote review window open at {url}\n")
        sys.stdout.flush()

        while not state["done_event"].wait(timeout=0.5):
            if state["continue_in_background"]:
                continue
            if (
                state["seen_client"]
                and int(state["active_streams"]) <= 0
                and (time.monotonic() - state["last_ping"] > 4.0)
            ):
                state["action"] = "window_closed"
                break
    except KeyboardInterrupt:
        state["action"] = "interrupted"
    finally:
        queue_state = state.get("queue_state")
        if isinstance(queue_state, dict):
            if not state.get("continue_in_background"):
                _cancel_queue_jobs(queue_state, args.drafts_dir, target_listing_id="all", mark_skipped=False)
            queue_state["stop_worker"].set()
            queue_state["wakeup"].set()
        state["closing"] = True
        server.shutdown()
        server.server_close()
        if session_file.exists():
            session_file.unlink()

    drafts = [item[1] for item in load_drafts(args.drafts_dir)]
    revisions = [
        {"listing_id": item["listing_id"], "dealer_name": item["dealer_name"], "note": item["ai_revision_note"]}
        for item in drafts
        if str(item.get("ai_revision_note", "")).strip()
    ]
    summary = {
        "action": state["action"],
        "sent_count": sum(1 for item in drafts if item.get("status") == "sent"),
        "approved_count": sum(1 for item in drafts if item.get("approved") and item.get("status") != "sent"),
        "skipped_count": sum(1 for item in drafts if item.get("status") == "skipped"),
        "ai_revisions": revisions,
    }
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0


def _cmd_close(args: argparse.Namespace) -> int:
    session_file = args.drafts_dir / ".ui_session.json"
    if not session_file.exists():
        sys.stdout.write("No active review window found.\n")
        return 0
    session_data = json.loads(session_file.read_text(encoding="utf-8"))
    port = int(session_data["port"])
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/shutdown",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3):
            sys.stdout.write("Closed active quote review window.\n")
    except urllib.error.URLError:
        sys.stdout.write("Stale review session cleared.\n")
    if session_file.exists():
        session_file.unlink()
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for managing email drafts, approvals, sending, and reply parsing."""
    parser = argparse.ArgumentParser(description="Manage car quote email drafts, approval-gated sends, and replies.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_conn = sub.add_parser("connect", help="Save local email login")
    p_conn.add_argument("profile_dir", type=Path)
    p_conn.add_argument("--email", default=None)
    p_conn.add_argument("--provider", choices=sorted(PROVIDER_SETTINGS), default=None)
    p_conn.add_argument("--password", default=None)
    p_conn.add_argument("--smtp-host", default=None)
    p_conn.add_argument("--smtp-port", default=None)
    p_conn.add_argument("--imap-host", default=None)
    p_conn.add_argument("--imap-port", default=None)
    p_conn.add_argument("--open-signup", action="store_true", help="Open browser to create a fresh email account")

    p_list = sub.add_parser("list", help="List numbered email drafts")
    p_list.add_argument("drafts_dir", type=Path)

    p_show = sub.add_parser("show", help="Show a numbered draft")
    p_show.add_argument("drafts_dir", type=Path)
    p_show.add_argument("index", type=int)

    p_edit = sub.add_parser("edit", help="Edit a numbered draft")
    p_edit.add_argument("drafts_dir", type=Path)
    p_edit.add_argument("index", type=int)
    p_edit.add_argument("--to", default=None)
    p_edit.add_argument("--subject", default=None)
    p_edit.add_argument("--body", default=None)

    p_send = sub.add_parser("send", help="Send approved drafts")
    p_send.add_argument("profile_dir", type=Path)
    p_send.add_argument("drafts_dir", type=Path)
    p_send.add_argument("--pick", type=int, nargs="+", default=None)
    p_send.add_argument("--approve-all", action="store_true")
    p_send.add_argument("--yes", action="store_true")

    p_chk = sub.add_parser("check-replies", help="Check inbox for dealer replies and log quotes")
    p_chk.add_argument("profile_dir", type=Path)
    p_chk.add_argument("--drafts-dir", type=Path, default=None)

    p_rev = sub.add_parser("review", help="Launch interactive Mini GUI to review, edit, approve, and send emails")
    p_rev.add_argument("profile_dir", type=Path)
    p_rev.add_argument("drafts_dir", type=Path)
    p_rev.add_argument("--no-open", action="store_true", help="Serve locally without launching browser window")
    p_rev.add_argument("--self-test", action="store_true", help="Run automated startup and health check then exit")

    p_cls = sub.add_parser("close", help="Close an open quote review Mini GUI session")
    p_cls.add_argument("drafts_dir", type=Path)

    args = parser.parse_args(argv)
    handlers = {
        "connect": _cmd_connect,
        "list": _cmd_list,
        "show": _cmd_show,
        "edit": _cmd_edit,
        "send": _cmd_send,
        "check-replies": _cmd_check_replies,
        "review": _cmd_review,
        "close": _cmd_close,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
