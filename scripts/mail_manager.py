"""Friendly email setup, draft viewer/editor, approval-gated sender, and reply monitor."""

import argparse
import email
import getpass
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


def parse_dealer_reply(body_text: str) -> dict[str, float | str | None]:
    """Extract OTD, selling price, doc fee, add-ons, and VIN from dealer email text."""
    def _num(pattern: re.Pattern[str]) -> float | None:
        match = pattern.search(body_text)
        return float(match.group(1).replace(",", "")) if match else None

    vin_match = VIN_RE.search(body_text)
    return {
        "quoted_otd_usd": _num(OTD_RE),
        "quoted_selling_price_usd": _num(SELLING_RE),
        "doc_fee_usd": _num(DOC_RE),
        "addons_usd": _num(ADDON_RE),
        "vin": vin_match.group(1) if vin_match else None,
    }


def append_quote_toml(profile_dir: Path, quote_entry: dict[str, Any]) -> Path:
    """Append a parsed dealer quote block into data/<profile>/quotes.toml."""
    quotes_path = profile_dir / "quotes.toml"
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
    existing = quotes_path.read_text(encoding="utf-8") if quotes_path.exists() else ""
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


def _extract_plain_body(raw_msg: email.message.Message) -> str:
    if raw_msg.is_multipart():
        for part in raw_msg.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes):
                    return payload.decode("utf-8", errors="replace")
    payload = raw_msg.get_payload(decode=True)
    return payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else str(payload or "")


def _cmd_check_replies(args: argparse.Namespace) -> int:
    cfg = json.loads(mail_config_path(args.profile_dir).read_text(encoding="utf-8"))
    sent_log = args.profile_dir / "sent_log.local.json"
    sent_items: list[dict[str, Any]] = json.loads(sent_log.read_text(encoding="utf-8")) if sent_log.exists() else []
    if not sent_items:
        sys.stdout.write("No sent emails logged yet.\n")
        return 0

    ctx = ssl.create_default_context()
    with imaplib.IMAP4_SSL(cfg["imap_host"], int(cfg["imap_port"]), ssl_context=ctx) as mailbox:
        mailbox.login(cfg["email"], cfg["password"])
        mailbox.select("INBOX")
        _, msg_nums = mailbox.search(None, "ALL")
        recent_ids = (msg_nums[0].split())[-50:]
        matched = 0
        for num in recent_ids:
            _, data_parts = mailbox.fetch(num, "(RFC822)")
            if not data_parts or not isinstance(data_parts[0], tuple):
                continue
            parsed_mail = email.message_from_bytes(data_parts[0][1])
            subj = str(parsed_mail.get("Subject", ""))
            body = _extract_plain_body(parsed_mail)
            for sent in sent_items:
                vin = sent.get("vin", "")
                if (vin and vin in (subj + body)) or (sent["subject"] and sent["subject"] in subj):
                    parsed_quote = parse_dealer_reply(body)
                    if parsed_quote["quoted_otd_usd"] or parsed_quote["quoted_selling_price_usd"]:
                        append_quote_toml(
                            args.profile_dir,
                            {
                                "listing_id": sent["listing_id"],
                                "quoted_selling_price_usd": parsed_quote["quoted_selling_price_usd"],
                                "quoted_otd_usd": parsed_quote["quoted_otd_usd"],
                                "addons_usd": parsed_quote["addons_usd"] or 0.0,
                                "doc_fee_usd": parsed_quote["doc_fee_usd"],
                                "retrieved": datetime.now(UTC).date().isoformat(),
                            },
                        )
                        matched += 1
                    else:
                        sys.stdout.write(f"Follow-up needed for {sent['listing_id']}: reply lacked clear OTD numbers.\n")
        sys.stdout.write(f"Checked inbox. Logged {matched} new dealer quote(s) into quotes.toml.\n")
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
                            save_draft(c_path, c_draft)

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
                initial_json = json.dumps(
                    {"account": account, "contact": contact, "drafts": drafts, "queue": queue}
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
                self._send_json(HTTPStatus.OK, {"account": account, "contact": contact, "drafts": drafts, "queue": queue})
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
