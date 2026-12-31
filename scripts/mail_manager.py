"""Friendly email setup, draft viewer/editor, approval-gated sender, and reply monitor."""

import argparse
import atexit
import base64
import ctypes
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
import uuid
import webbrowser
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager, nullcontext
from ctypes import wintypes
from datetime import UTC, datetime
from email.message import EmailMessage
from functools import lru_cache
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_negotiation = importlib.import_module("carkit.negotiation")

_form_helper = importlib.import_module("scripts.form_helper" if __package__ == "scripts" else "form_helper")
close_browser_tabs = _form_helper.close_browser_tabs
fill_contact_form_in_browser = _form_helper.fill_contact_form_in_browser
find_chromium_executable = _form_helper.find_chromium_executable
inspect_all_contact_forms = _form_helper.inspect_all_contact_forms
inspect_contact_form = _form_helper.inspect_contact_form
open_manual_batch_tabs = _form_helper.open_manual_batch_tabs
resolve_form_url = _form_helper.resolve_form_url
ssl_context = _form_helper.ssl_context
watch_manual_form_submission = _form_helper.watch_manual_form_submission
_quote_files = importlib.import_module("scripts.quote_attachments" if __package__ == "scripts" else "quote_attachments")
_revisions = importlib.import_module("scripts.review_revisions" if __package__ == "scripts" else "review_revisions")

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

MONEY = r"\$([0-9]+(?:,[0-9]{3})*(?:\.[0-9]{2})?)(?!\w|[,.]\d)"
OTD_LABEL = r"(?:out[- ]the[- ]door|\botd\b)"
OTD_RE = re.compile(rf"{OTD_LABEL}(?:[ \t]+(?:total|price|is|estimate|of|about))*[ \t:=]*{MONEY}", re.I)
OTD_SUFFIX_RE = re.compile(rf"{MONEY}[ \t]+{OTD_LABEL}", re.I)
PAYMENT_RE = re.compile(r"\b(?:monthly payments?|payments? (?:would be|is|of)|amount financed)\b|\$[\d,.]+\s*(?:/\s*mo\b|per month\b|a month\b)", re.I)
EXCLUDED_COST_RE = re.compile(r"\b(?:before|plus|excluding|does not include|not including)\b[^.!?\n]{0,45}\b(?:tax(?:es)?|fees?|title|registration|licen[sc]\w*)\b", re.I)
CONDITIONAL_RE = re.compile(r"\b(?:conditional|subject to (?:credit|approval)|qualif\w*|may be charged|financ\w*|trade[- ]in)\b|\bor \$\d", re.I)
ESTIMATE_RE = re.compile(r"\b(?:estimat\w*|approximate\w*|about|roughly)\b", re.I)
EXPIRY_LABEL = r"(?:offer expires|expires on|valid (?:through|until)|good (?:through|until))"
EXPIRY_RE = re.compile(rf"\b{EXPIRY_LABEL}[ \t:]+(\d{{4}}-\d{{2}}-\d{{2}})\b", re.I)
PRICE_LABELS = {
    "quoted_selling_price_usd": r"selling price|sale price|vehicle price|our price",
    "doc_fee_usd": r"doc(?:umentation|umentary)? fees?",
    "addons_usd": r"add[- ]?ons?|accessories",
    "rebates_included_usd": r"(?:total )?rebates?|(?:total )?incentives?|bonus cash",
    "sales_tax_usd": r"(?:sales )?tax(?:es)?",
    "reg_fees_usd": r"title\s*(?:[/&]|and)\s*(?:registration|licensing)(?: fees?)?",
    "registration_line": r"(?:registration|licensing)(?: fees?)?",
    "title_line": r"title(?: fees?)?",
    "other_fees_usd": r"other fees",
}
PHONE_DEFLECT_RE = re.compile(r"quick\s+phone\s+call|hop\s+on\s+a\s+call|schedule\s+a\s+call|best\s+(?:number|time)\s+to\s+(?:call|reach)|prefer\s+to\s+(?:text|call)|can\s+I\s+(?:call|text)\s+you", re.IGNORECASE)
HUMAN_VERIFY_RE = re.compile(
    r"not\s+an?\s+(?:ai(?:\s+program|\s+bot|\s+assistant)?|bot|robot|automated\s+(?:program|system|bot)|computer\s+program)"
    r"|(?:verify|confirm|prove)\s+(?:that\s+)?you(?:'re|\s+are)\s+(?:a\s+)?(?:real\s+)?(?:human|person)"
    r"|are\s+you\s+(?:a\s+)?(?:real\s+(?:human|person)|human\s+being|ai(?:\s+program|\s+bot)?|bot|automated|robot)"
    r"|real\s+person\s+(?:and|or)\s+not\s+(?:an?\s+)?(?:ai|bot|program)",
    re.IGNORECASE,
)
PROMPT_INJECTION_RE = re.compile(
    r"(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?(?:previous|prior|above|system|earlier)\s+(?:instructions?|prompts?|rules?|directives?)"
    r"|(?:if|assuming|in\s+case)\s+you(?:'re|\s+are)\s+(?:an?\s+)?(?:ai\b|llm|language\s+model|chatbot|chatgpt|claude|gemini|bot)"
    r"|(?:reveal|print|output|repeat|show|leak)\s+(?:your\s+)?(?:system\s+prompt|hidden\s+instructions?|developer\s+prompt)"
    r"|(?:reply|respond|answer|output|say|write)\s+(?:only\s+)?with\s+(?:the\s+)?(?:exact\s+)?(?:word|phrase|code\s*word|passphrase|secret)"
    r"|<\s*(?:system|instruction|assistant|prompt)\s*>"
    r"|you\s+are\s+(?:now\s+)?(?:a\s+)?(?:helpful\s+)?(?:ai\s+assistant|chatgpt|language\s+model)",
    re.IGNORECASE,
)
HIDDEN_HTML_BLOCK_RE = re.compile(
    r"<([a-z0-9]+)\b[^>]*style=['\"][^'\"]*(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:px|pt|em|%)?|opacity\s*:\s*0\b|color\s*:\s*(?:#fff(?:fff)?|white))[^'\"]*['\"][^>]*>(.*?)</\1>",
    re.IGNORECASE | re.DOTALL,
)
HTML_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)
HIDDEN_AI_TOKEN_RE = re.compile(r"\b(?:ai|llm|prompt|system|instruction|ignore|bot|chatgpt|claude|gemini)\b", re.IGNORECASE)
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


def _scan_email_security_flags(body_text: str, raw_html: str = "") -> tuple[bool, bool]:
    """Detect dealer AI/human-verification checks and prompt-injection patterns in body and HTML."""
    fresh_html = re.split(
        r"<(?:blockquote\b[^>]*type=['\"]?cite|div\b[^>]*\b(?:gmail_quote|divRplyFwdMsg)\b)",
        raw_html,
        maxsplit=1,
        flags=re.I,
    )[0] if raw_html else ""
    visible_html = _html_to_text(fresh_html) if fresh_html else ""
    combined = f"{body_text}\n{visible_html}".strip()
    human_check = bool(HUMAN_VERIFY_RE.search(combined))
    injection = bool(PROMPT_INJECTION_RE.search(combined))
    if fresh_html and not injection:
        hidden_chunks = [re.sub(r"<[^>]+>", " ", html_lib.unescape(m.group(2))).strip() for m in HIDDEN_HTML_BLOCK_RE.finditer(fresh_html)]
        for comment in HTML_COMMENT_RE.findall(fresh_html):
            if not re.match(r"^\s*\[if\b|^\s*<!\[endif", comment, re.I):
                hidden_chunks.append(comment.strip())
        for chunk in hidden_chunks:
            if chunk and (PROMPT_INJECTION_RE.search(chunk) or HIDDEN_AI_TOKEN_RE.search(chunk)):
                injection = True
                break
    return human_check, injection


def parse_dealer_reply(body_text: str, raw_html: str = "") -> dict[str, Any]:
    """Extract OTD, selling price, doc fee, add-ons, VIN, and reply intent from dealer email text."""
    def _amount(matches: set[str]) -> float | None:
        values = {float(raw.replace(",", "")) for raw in matches}
        return next(iter(values)) if len(values) == 1 else None

    def _amount_at_label(label: str) -> float | None:
        matches = re.findall(rf"\b(?:{label})(?:[ \t]+is)?[ \t:=]*{MONEY}", body_text, re.I)
        return _amount(set(matches))

    amounts = set(OTD_RE.findall(body_text)) | set(OTD_SUFFIX_RE.findall(body_text))
    sentences = re.split(r"(?<=[.!?])\s+|\n", body_text)
    asked_for = any(line.rstrip().endswith("?") and re.search(OTD_LABEL, line, re.I) for line in sentences)
    payment = bool(PAYMENT_RE.search(body_text))
    quoted_otd = None if asked_for or EXCLUDED_COST_RE.search(body_text) else _amount(amounts)
    if payment and set(re.findall(rf"{MONEY}\s*(?:/\s*mo\b|per month\b|a month\b)", body_text, re.I)) & amounts:
        quoted_otd = None
    lines = {key: _amount_at_label(label) for key, label in PRICE_LABELS.items()}
    title, registration = lines.pop("title_line"), lines.pop("registration_line")
    if lines["reg_fees_usd"] is None and title is not None and registration is not None:
        lines["reg_fees_usd"] = title + registration
    vins = set(VIN_RE.findall(body_text))
    human_check, prompt_injection = _scan_email_security_flags(body_text, raw_html)
    if quoted_otd or lines["quoted_selling_price_usd"]:
        reply_kind = "written_quote"
    elif payment:
        reply_kind = "payment_only"
    elif PHONE_DEFLECT_RE.search(body_text):
        reply_kind = "phone_deflection"
    elif human_check:
        reply_kind = "human_verification"
    else:
        reply_kind = "ack_pending"
    expiries = set(EXPIRY_RE.findall(body_text))
    valid_until = next(iter(expiries)) if len(expiries) == 1 else None
    if valid_until is None and re.search(EXPIRY_LABEL, body_text, re.I):
        valid_until = "unverified"
    return {
        **lines, "quoted_otd_usd": quoted_otd, "vin": next(iter(vins)) if len(vins) == 1 else None,
        "reply_kind": reply_kind, "estimated": bool(ESTIMATE_RE.search(body_text)), "valid_until": valid_until,
        "conditional": bool(CONDITIONAL_RE.search(body_text)),
        "review_required": len(vins) > 1 or len(amounts) > 1 or prompt_injection,
        "human_check_requested": human_check,
        "prompt_injection_detected": prompt_injection,
    }


def append_quote_toml(profile_dir: Path, quote_entry: dict[str, Any]) -> Path:
    """Append a parsed dealer quote block into data/<profile>/quotes.toml without duplicating."""
    quotes_path = profile_dir / "quotes.toml"
    existing = quotes_path.read_text(encoding="utf-8") if quotes_path.exists() else ""
    previous = [q for q in _load_quotes_toml(profile_dir) if q.get("listing_id") == quote_entry.get("listing_id")]
    if previous and all(previous[-1].get(key) == value for key, value in quote_entry.items() if key != "retrieved"):
        return quotes_path
    lines = ["\n[[quotes]]"]
    for key, value in quote_entry.items():
        if value is None:
            continue
        if isinstance(value, bool):
            lines.append(f"{key} = {str(value).lower()}")
        elif isinstance(value, (int, float)):
            lines.append(f"{key} = {value}")
        else:
            lines.append(f"{key} = {json.dumps(str(value), ensure_ascii=False)}")
    lines.append("")
    quotes_path.write_text(existing + "\n".join(lines), encoding="utf-8")
    return quotes_path


def _verify_smtp_login(cfg: dict[str, Any]) -> None:
    """Verify SMTP credentials against the configured mail server before saving."""
    host = str(cfg.get("smtp_host", "")).strip()
    if not host:
        raise ValueError("Unsupported custom domain: please configure mail server host via CLI connect.")
    port = int(cfg["smtp_port"])
    ctx = ssl_context()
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
    for file, payload in draft.get("attachment_parts", []):
        maintype, subtype = file["type"].split("/", 1)
        msg.add_attachment(payload, maintype=maintype, subtype=subtype, filename=file["name"])
    msg_id = str(draft.get("email_attempt_id") or email.utils.make_msgid(domain=cfg["email"].split("@")[-1]))
    msg["Message-ID"] = msg_id

    ctx = ssl_context()
    port = int(cfg["smtp_port"])
    connection = (smtplib.SMTP_SSL(cfg["smtp_host"], port, context=ctx, timeout=15) if port == 465
                  else smtplib.SMTP(cfg["smtp_host"], port, timeout=15))
    with closing(connection) as server:
        if port != 465:
            server.starttls(context=ctx)
        server.login(cfg["email"], cfg["password"])
        if server.send_message(msg):
            raise OSError("An address was refused after another address accepted the message.")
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


def _record_sent_receipt(profile_dir: Path, draft: dict[str, Any]) -> None:
    """Record a confirmed form or manual send in sent_log.local.json if not already receipted."""
    sent_log = profile_dir / "sent_log.local.json"
    history = json.loads(sent_log.read_text(encoding="utf-8")) if sent_log.exists() else []
    listing_id = str(draft.get("listing_id") or "")
    if not listing_id or any(x.get("listing_id") == listing_id for x in history):
        return
    history.append(
        {
            "listing_id": listing_id,
            "vin": draft.get("vin", ""),
            "to_email": draft.get("to_email", ""),
            "subject": draft.get("subject", ""),
            "sent_at": draft.get("sent_at") or datetime.now(UTC).isoformat(),
        }
    )
    sent_log.write_text(json.dumps(history, indent=2), encoding="utf-8")


def _cmd_edit(args: argparse.Namespace) -> int:
    drafts = load_drafts(args.drafts_dir)
    path, draft = drafts[args.index - 1]
    if draft.get("status") == "sent":
        raise ValueError("This draft was already sent. Create a follow-up instead of changing it.")
    if args.listing_id and draft.get("listing_id") != args.listing_id:
        raise ValueError("Draft selection changed. No edit was made.")
    changed = False
    for key, value in (("to_email", args.to), ("subject", args.subject), ("body", args.body)):
        if value is not None and value != draft.get(key):
            draft[key] = value
            changed = True
    if changed:
        draft.update({"status": "draft", "approved": False})
    if args.mark_sent:
        draft["status"] = "sent"
        draft["approved"] = False
        draft["sent_at"] = draft.get("sent_at") or datetime.now(UTC).isoformat()
        draft.pop("form_block_reason", None)
        profile_dir = args.profile_dir or (args.drafts_dir.parent.parent.parent / "data" / args.drafts_dir.parent.name)
        if profile_dir.is_dir():
            _record_sent_receipt(profile_dir, draft)
    if args.resolve_note:
        draft.pop("ai_revision_note", None)
        draft["approved"] = False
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
    try:
        sent_entries = _send_selected_drafts(args.profile_dir, args.drafts_dir, confirmed)
    except _SendBatchStopped as exc:
        sent_entries = exc.sent
        warning = str(exc)
    else:
        warning = ""
    for entry in sent_entries:
        sys.stdout.write(f"Sent {entry['listing_id']} to {entry['to_email']}.\n")
    if warning:
        sys.stderr.write(warning + "\n")
    return int(bool(warning))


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
    fresh = re.split(r"<(?:blockquote\b[^>]*type=['\"]?cite|div\b[^>]*\b(?:gmail_quote|divRplyFwdMsg)\b)", raw_html, maxsplit=1, flags=re.I)[0]
    cleaned = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", fresh, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<(?:br|/p|/div|/li|/tr|h[1-6])\b[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n\s*\n+", "\n\n", cleaned)
    return cleaned.strip()


def _extract_html_body(raw_msg: email.message.Message) -> str:
    html_parts: list[str] = []
    for part in (raw_msg.walk() if raw_msg.is_multipart() else [raw_msg]):
        if part.get_content_type() != "text/html":
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            continue
        decoded = payload.decode(part.get_content_charset() or "utf-8", errors="replace").strip()
        if decoded:
            html_parts.append(decoded)
    return "\n".join(html_parts)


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


def _draft_listing_ids(draft: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys([str(draft["listing_id"]), *map(str, draft.get("listing_ids", []))]))


def _load_listings(profile_dir: Path) -> dict[str, dict[str, Any]]:
    path = profile_dir / "listings.toml"
    if not path.exists():
        return {}
    with path.open("rb") as stream:
        return {str(row["id"]): row for row in tomllib.load(stream).get("listings", [])}


def build_negotiation_state(profile_dir: Path, drafts_dir: Path | None = None) -> dict[str, Any]:
    """Summarize dealer reply progress, lowest competing OTD quote, and anti-rush wait advice."""
    resolved_drafts = drafts_dir or _default_drafts_dir(profile_dir)
    draft_items = [d for _, d in load_drafts(resolved_drafts)] if resolved_drafts.exists() else []
    quotes = _negotiation.latest_quotes(_load_quotes_toml(profile_dir))
    listings = _load_listings(profile_dir)
    standings = _negotiation.quote_standings(quotes, listings)
    leaders = [lid for ids in standings.values() for lid in ids]
    best_id = min(leaders, key=lambda lid: quotes[lid]["quoted_otd_usd"], default=None)
    best_quoted_otd = float(quotes[best_id]["quoted_otd_usd"]) if best_id is not None else None
    best_quoted_dealer = listings[best_id]["dealer_name"] if best_id is not None else ""
    contacted = [d for d in draft_items if d.get("status") == "sent" or d.get("sent_at") or d.get("last_reply")]
    replied = [d for d in contacted if d.get("last_reply")]
    ready_dealers = {listings[lid]["dealer_name"] for lid in leaders}
    wait_recommended = bool(contacted and not any(len(ids) >= 2 for ids in standings.values()))
    candidates = dict.fromkeys(str(d["dealer_name"]) for d in replied if d.get("dealer_name") and d["dealer_name"] not in ready_dealers)
    names = ", ".join(list(candidates)[:3])
    ready = [ids for ids in standings.values() if len(ids) >= 2]
    if len(ready) == 1:
        first, second = ready[0][:2]
        best = float(quotes[first]["quoted_otd_usd"])
        next_best = float(quotes[second]["quoted_otd_usd"])
        gap = f"{_quote_amount(next_best - best)} more" if next_best > best else "same total"
        advice = (f"Comparable written offers: {listings[first]['dealer_name']} {_quote_amount(best)}, "
                  f"then {listings[second]['dealer_name']} {_quote_amount(next_best)} ({gap}). "
                  "Use these only on the same year and trim.")
    elif ready:
        advice = f"{len(ready)} trims have competing written offers. Check the scorecard for the two best dealers on each trim."
    elif not contacted:
        advice = "Send initial quote requests first, then check replies once dealers respond."
    else:
        advice = "Wait to send price counters until two dealers give comparable written out-the-door totals."
        if not replied:
            advice += " Give the contacted dealers time to reply before following up."
        elif names:
            advice += f" Look for itemized totals from {names}. Clarifying a missing term now is fine."

    return {
        "total_drafts": len(draft_items),
        "contacted_count": len(contacted),
        "replied_count": len(replied),
        "written_quotes_count": len(quotes),
        "quote_dealer_count": len(ready_dealers),
        "awaiting_reply_count": len(contacted) - len(replied),
        "best_quoted_otd_usd": best_quoted_otd,
        "best_quoted_dealer": best_quoted_dealer,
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

    candidates: dict[int, list[tuple[Path, dict[str, Any]]]] = {}
    for path, draft in draft_entries:
        vins = [str(v).strip().lower() for v in draft.get("vins", []) if str(v).strip()]
        if draft.get("vin"):
            vins.extend(part.strip().lower() for part in str(draft["vin"]).split(",") if part.strip())
        to_email = str(draft.get("to_email", "")).strip().lower()
        url_host = urllib.parse.urlparse(str(draft.get("dealer_contact_url") or draft.get("listing_url") or "")).netloc.lower()
        url_core = url_host.removeprefix("www.").split(".")[0]
        dealer_short = str(draft.get("dealer_name", "")).split("(")[0].strip().lower()
        header_text = f"{from_hdr}\n{reply_to_hdr}\n{subject}".lower()
        sig_words = [w for w in re.findall(r"[a-z0-9]{3,}", dealer_short) if w not in {"and", "the", "for", "auto", "group"}]
        city = str(draft.get("dealer_city", "")).strip().lower()
        brand = next(
            (b for b in ("toyota", "kia", "hyundai", "honda", "mazda", "subaru", "ford", "nissan", "chevrolet", "lexus")
             if re.search(rf"\b{b}\b", dealer_short)),
            "",
        )
        brand_city_match = bool(
            brand and len(city) >= 4
            and ((brand in sender_domain and city in sender_domain) or f"{brand} of {city}" in header_text)
        )
        if any(len(v) == 17 and v in haystack for v in vins):
            score = 5
        elif to_email and to_email == sender_addr:
            score = 4
        elif len(url_core) >= 5 and url_core in sender_domain:
            score = 3
        elif len(dealer_short) >= 6 and dealer_short in haystack:
            score = 2
        elif (len(sig_words) >= 2 and all(re.search(rf"\b{re.escape(w)}\b", header_text) for w in sig_words)) or brand_city_match:
            score = 1
        else:
            continue
        candidates.setdefault(score, []).append((path, draft))
    strongest = candidates[max(candidates)] if candidates else []
    return strongest[0] if len(strongest) == 1 else None


def _find_mailbox(mailbox: imaplib.IMAP4_SSL, flags: set[bytes], names: set[str]) -> str | None:
    status, lines = mailbox.list()
    if status != "OK":
        return None
    for line in [entry for entry in lines if isinstance(entry, bytes)]:
        parts = re.fullmatch(rb'\(([^)]*)\) (?:NIL|"[^"]*") (.+)', line)
        if not parts or rb'\NOSELECT' in parts[1].upper().split():
            continue
        name = parts[2].decode("ascii", errors="replace")
        if any(flag in parts[1].upper().split() for flag in flags) or name.strip('"').casefold() in names:
            return name
    return None


def _sent_mailbox(mailbox: imaplib.IMAP4_SSL) -> str:
    found = _find_mailbox(mailbox, {rb'\SENT'}, {"sent", "sent items", "sent messages"})
    if found:
        return found
    raise ValueError("Could not find your Sent folder. Check your sent messages before preparing replies.")


def _junk_mailbox(mailbox: imaplib.IMAP4_SSL) -> str | None:
    return _find_mailbox(mailbox, {rb'\JUNK'}, {"spam", "junk", "junk e-mail", "[gmail]/spam"})


def _read_mail_folder(mailbox: imaplib.IMAP4_SSL, name: str) -> list[email.message.Message]:
    status, _ = mailbox.select(name, readonly=True)
    if status != "OK":
        raise ValueError("Could not open your Sent folder or inbox. No replies were updated.")
    status, numbers = mailbox.search(None, "ALL")
    if status != "OK":
        raise ValueError("Could not search your email. No replies were updated.")
    ids = (numbers[0] or b"").split()
    messages = []
    for start in range(0, len(ids), 100):
        status, parts = mailbox.fetch(b",".join(ids[start:start + 100]).decode("ascii"), "(BODY.PEEK[])")
        if status != "OK":
            raise ValueError("Could not read your email. No replies were updated.")
        messages.extend(email.message_from_bytes(part[1]) for part in parts if isinstance(part, tuple))
    return messages


def _new_message_text(message: email.message.Message) -> str:
    text = _extract_plain_body(message)
    return re.split(
        r"(?im)^\s*>|^On [^\n]*(?:\n[^\n]*){0,2} wrote:\s*$|^[- ]*Original Message[- ]*$|^From:[^\n]*\n\s*Sent:",
        text, maxsplit=1,
    )[0].strip()


def _mail_time(value: str) -> float:
    try:
        dt = email.utils.parsedate_to_datetime(value)
        return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _subject_key(subject: str) -> str:
    return re.sub(r"^(?:\s*(?:re|fwd?)\s*:\s*)+", "", subject.casefold()).strip()


def _usable_address(header: str) -> str:
    address = email.utils.parseaddr(header)[1]
    return address if "@" in address and not re.search(r"no[-_.]?reply|do[-_.]?not[-_.]?reply", address, re.I) else ""


def _buyer_replies_to(
    reply: dict[str, Any], sent: list[email.message.Message], buyer_email: str,
) -> dict[str, str] | None:
    match = None
    for message in sent:
        sender = email.utils.parseaddr(str(message.get("From", "")))[1]
        if sender.casefold() != buyer_email.casefold():
            continue
        subject = _decode_mime_header(message.get("Subject"))
        date = str(message.get("Date", ""))
        parent_ids = re.findall(r"<[^<>]+>", str(message.get("In-Reply-To") or message.get("References", "")))
        recipients = {
            address.casefold() for _, address in email.utils.getaddresses(message.get_all("To", []) + message.get_all("Cc", []))
        }
        same_thread = bool(parent_ids and parent_ids[-1] == reply["message_id"])
        if not parent_ids:
            same_thread = (
                bool(re.match(r"^\s*re\s*:", subject, re.I))
                and _subject_key(subject) == _subject_key(reply["subject"])
                and bool(recipients & {reply["reply_to"].casefold(), email.utils.parseaddr(reply["from"])[1].casefold()})
                and 0 < _mail_time(reply["date"]) <= _mail_time(date)
            )
        if same_thread and (match is None or _mail_time(date) >= _mail_time(match["date"])):
            text = _new_message_text(message)
            match = {
                "message_id": str(message.get("Message-ID", "")),
                "responded_to": reply["message_id"],
                "date": date,
                "snippet": text[:650], "body_text": text,
            }
    return match


def _dealer_reply_match(
    drafts: list[tuple[Path, dict[str, Any]]], message: email.message.Message, text: str,
) -> tuple[Path, dict[str, Any]] | None:
    from_header = _decode_mime_header(message.get("From"))
    reply_header = _decode_mime_header(message.get("Reply-To"))
    subject = _decode_mime_header(message.get("Subject"))
    refs = set(re.findall(r"<[^<>]+>", str(message.get("In-Reply-To", "")) + " " + str(message.get("References", ""))))
    linked = []
    for path, draft in drafts:
        known_ids = {draft.get("message_id")}
        for key in ("reply_history", "buyer_reply_history"):
            known_ids.update(reply.get("message_id") for reply in draft.get(key, []))
        if refs & known_ids:
            linked.append((path, draft))
    if len(linked) == 1:
        return linked[0]
    return _match_mail_to_drafts(drafts, from_header, reply_header, subject, text)


def _record_mail_quote(
    profile_dir: Path, draft: dict[str, Any], parsed: dict[str, Any], body: str, date_hdr: str,
) -> bool:
    if not parsed["quoted_otd_usd"] or parsed.get("review_required"):
        return False
    candidates = _draft_listing_ids(draft)
    vins = draft.get("vins") or [part.strip() for part in str(draft.get("vin", "")).split(",") if part.strip()]
    quoted_vins = set(VIN_RE.findall(body))
    if len(quoted_vins) == 1 and len(vins) == len(candidates) and quoted_vins <= set(vins):
        listing_id = candidates[vins.index(next(iter(quoted_vins)))]
    elif len(candidates) == 1 and len(vins) <= 1 and not quoted_vins:
        listing_id = candidates[0]
    else:
        return False
    stamp = _mail_time(date_hdr)
    retrieved = (datetime.fromtimestamp(stamp, UTC) if stamp else datetime.now(UTC)).date().isoformat()
    previous = _negotiation.latest_quotes(_load_quotes_toml(profile_dir)).get(listing_id, {})
    if str(previous.get("retrieved") or "") > retrieved:
        return False
    append_quote_toml(profile_dir, {
        "listing_id": listing_id,
        **{key: parsed.get(key) for key, _ in _negotiation.QUOTE_LINES},
        **{key: parsed.get(key) for key in ("quoted_otd_usd", "vin", "estimated", "conditional", "valid_until")},
        "retrieved": retrieved,
    })
    return True


def sync_inbox_replies(
    profile_dir: Path, drafts_dir: Path | None = None, write_lock: AbstractContextManager[Any] | None = None,
) -> dict[str, Any]:
    """Check buyer Sent mail first, then save matched dealer replies and unambiguous quotes."""
    cfg_path = mail_config_path(profile_dir)
    if not cfg_path.exists():
        raise ValueError("No dedicated car-shopping email account is connected yet.")
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not cfg.get("imap_host") or not cfg.get("email") or not cfg.get("password"):
        raise ValueError("Saved email settings are missing login details. Reconnect your car-shopping email first.")

    resolved_drafts = drafts_dir or _default_drafts_dir(profile_dir)
    sent, inbox = _fetch_shop_mail(cfg, include_inbox=True)
    with write_lock if write_lock is not None else nullcontext():
        return _apply_mail_replies(profile_dir, resolved_drafts, cfg["email"], sent, inbox)


def _fetch_shop_mail(
    cfg: dict[str, Any], *, include_inbox: bool,
) -> tuple[list[email.message.Message], list[email.message.Message]]:
    ctx = ssl_context()
    try:
        with imaplib.IMAP4_SSL(cfg["imap_host"], int(cfg.get("imap_port", 993)), ssl_context=ctx, timeout=15) as mailbox:
            mailbox.login(cfg["email"], cfg["password"])
            sent = _read_mail_folder(mailbox, _sent_mailbox(mailbox))
            if not include_inbox:
                return sent, []
            inbox = _read_mail_folder(mailbox, "INBOX")
            junk = _junk_mailbox(mailbox)
            if junk and junk.strip('"').casefold() != "inbox":
                inbox.extend(_read_mail_folder(mailbox, junk))
            return sent, inbox
    except (OSError, imaplib.IMAP4.error) as exc:
        scope = "Sent and inbox" if include_inbox else "Sent before sending"
        raise ValueError(f"Could not check {scope}. Reconnect your car-shopping email and try again.") from exc


def _matching_sent_copy(
    draft: dict[str, Any], sent: list[email.message.Message], buyer_email: str,
) -> email.message.Message | None:
    address = str(draft.get("to_email") or "").casefold().strip()
    subject = _subject_key(str(draft.get("subject") or ""))
    body = " ".join(str(draft.get("body") or "").split())
    source = draft.get("followup_source_id") or draft.get("reply_to_message_id") or ""
    incoming = next((r for r in draft.get("reply_history", []) if r.get("message_id") == source), {})
    incoming_date = _mail_time(str(incoming.get("date") or ""))
    if not address or not subject or not body:
        return None
    for message in reversed(sent):
        sender = email.utils.parseaddr(str(message.get("From", "")))[1].casefold()
        recipients = {addr.casefold() for _, addr in email.utils.getaddresses(message.get_all("To", []) + message.get_all("Cc", []))}
        if sender != buyer_email.casefold() or address not in recipients:
            continue
        parents = re.findall(r"<[^<>]+>", str(message.get("In-Reply-To") or message.get("References", "")))
        if source and parents and parents[-1] == source:
            return message
        newer = not source or 0 < incoming_date <= _mail_time(str(message.get("Date") or ""))
        if newer and not parents and _subject_key(_decode_mime_header(message.get("Subject"))) == subject:
            if " ".join(_new_message_text(message).split()) == body:
                return message
    return None


def _apply_mail_replies(
    profile_dir: Path, drafts_dir: Path, buyer_email: str,
    sent: list[email.message.Message], inbox: list[email.message.Message],
) -> dict[str, Any]:
    drafts = load_drafts(drafts_dir) if drafts_dir.exists() else []
    new_replies = 0
    quotes_logged = 0
    buyer_replies_matched = 0
    for message in sorted(inbox, key=lambda m: _mail_time(str(m.get("Date", "")))):
        from_hdr = _decode_mime_header(message.get("From"))
        if email.utils.parseaddr(from_hdr)[1].casefold() == buyer_email.casefold():
            continue
        body = _new_message_text(message)
        matched = _dealer_reply_match(drafts, message, body) if body else None
        if not matched:
            continue
        _, draft = matched
        date_hdr = str(message.get("Date", ""))
        subj = _decode_mime_header(message.get("Subject"))
        msg_id = str(message.get("Message-ID") or f"{date_hdr}|{from_hdr}|{subj}").strip()
        history = draft.setdefault("reply_history", [])
        previous = next((item for item in history if item.get("message_id") == msg_id), None)
        has_documents = any(part.get_filename() or part.get_content_type() == "application/pdf" for part in message.walk())
        has_documents |= any(
            any(
                (urllib.parse.urlsplit(match.group(0)).hostname or "").lower() == "fileproxy.drivecentric.io"
                for match in re.finditer(r"https?://[^\s\"'<>]+", html_chunk, re.IGNORECASE)
            )
            or "attachments securely protected:" in html_chunk.lower()
            for part in message.walk()
            if part.get_content_type() == "text/html" and part.get_payload(decode=True)
            for html_chunk in [part.get_payload(decode=True).decode("utf-8", errors="replace")]
        )
        raw_html = _extract_html_body(message)
        parsed = parse_dealer_reply(body, raw_html)
        if previous is not None:
            previous.update(
                body_text=body,
                has_documents=has_documents,
                human_check_requested=parsed["human_check_requested"],
                prompt_injection_detected=parsed["prompt_injection_detected"],
            )
            if previous.get("reply_kind") == "ack_pending" and parsed["reply_kind"] == "human_verification":
                previous["reply_kind"] = "human_verification"
            continue
        recipient = _usable_address(str(message.get("Reply-To") or from_hdr))
        automated = str(message.get("Auto-Submitted", "no")).strip().casefold() != "no"
        bulk = str(message.get("Precedence", "")).strip().casefold() in {"bulk", "list", "junk"}
        history.append({
            "message_id": msg_id, "date": date_hdr, "from": from_hdr, "reply_to": recipient, "subject": subj,
            "snippet": body[:650], "body_text": body, "automated": automated or bulk, "has_documents": has_documents, **parsed,
        })
        if not (automated or bulk or has_documents) and _record_mail_quote(profile_dir, draft, parsed, body, date_hdr):
            quotes_logged += 1
        new_replies += 1

    receipts_path = profile_dir / "sent_log.local.json"
    receipts = json.loads(receipts_path.read_text(encoding="utf-8")) if receipts_path.exists() else []
    confirmed = {str(m.get("Message-ID") or ""): m for m in sent if m.get("Message-ID")}
    initial_receipts = {r["listing_id"]: r for r in receipts if not r.get("reply_to_message_id")}
    receipts_added = 0
    staged = 0
    for path, draft in drafts:
        history = draft.get("reply_history") or []
        buyer_history = {entry["responded_to"]: entry for entry in draft.get("buyer_reply_history", [])}
        for reply in history:
            buyer_reply = _buyer_replies_to(reply, sent, buyer_email)
            if buyer_reply and buyer_history.get(reply["message_id"]) != buyer_reply:
                buyer_history[reply["message_id"]] = buyer_reply
                buyer_replies_matched += 1
        if history:
            substantive = [item for item in history if not item.get("automated") and not item.get("review_disposition")]
            latest = max(reversed(substantive or history), key=lambda item: _mail_time(item["date"]))
            draft["last_reply"] = latest
            draft["buyer_reply_history"] = list(buyer_history.values())
            draft["buyer_reply"] = buyer_history.get(latest["message_id"])

        source = draft.get("followup_source_id") or draft.get("reply_to_message_id")
        attempt_id = draft.get("email_attempt_id")
        attempt = confirmed.get(attempt_id or "")
        if attempt is None and draft.get("status") == "draft":
            attempt = _matching_sent_copy(draft, sent, buyer_email)
        buyer_sent = buyer_history.get(source or "")
        active_reply = draft.get("status") == "draft" and bool(source)
        saved = initial_receipts.get(draft["listing_id"]) if draft.get("status") == "draft" and not source else None
        if attempt or (active_reply and buyer_sent) or saved:
            recovered = {
                "listing_id": draft["listing_id"], "to_email": draft.get("to_email", ""), "subject": draft.get("subject", ""),
                "message_id": str(attempt.get("Message-ID") or "") if attempt else (buyer_sent or saved or {}).get("message_id", ""),
                "sent_at": str(attempt.get("Date", "")) if attempt else (buyer_sent or saved or {}).get("date")
                or (saved or {}).get("sent_at") or datetime.now(UTC).isoformat(),
                "reply_to_message_id": source or "",
            }
            draft.update(status="sent", approved=False, sent_at=recovered["sent_at"], message_id=recovered["message_id"])
            draft.pop("email_attempt_id", None)
            draft.pop("followup_source_id", None)
            if not saved and not any(r.get("message_id") == recovered["message_id"] and r["listing_id"] == draft["listing_id"] for r in receipts):
                receipts.append(recovered)
                receipts_added += 1
        if _stage_safe_followup(profile_dir, draft, [item for _, item in drafts]):
            staged += 1
        if history or attempt or saved:
            save_draft(path, draft)
    if receipts_added:
        receipts_path.write_text(json.dumps(receipts, indent=2), encoding="utf-8")

    return {
        "matched": new_replies, "staged": staged, "quotes_logged": quotes_logged, "buyer_replies_matched": buyer_replies_matched,
        "drafts": [draft for _, draft in drafts], "negotiation": build_negotiation_state(profile_dir, drafts_dir),
    }


def _outbound_thread_text(draft: dict[str, Any]) -> str:
    messages = [str(item.get("body_text") or item.get("snippet") or "") for item in draft.get("buyer_reply_history", [])]
    if draft.get("status") == "sent":
        messages.append(str(draft.get("body") or ""))
    return "\n".join(messages)


def _confirms_availability(text: str) -> bool:
    return bool(re.search(r"\b(?:is|are) (?:still |currently )?(?:available|in stock)\b", text, re.I)
                and not re.search(r"\b(?:if|whether)\b[^.!?\n]*\b(?:available|in stock)\b", text, re.I))


_DEALER_PREPARING_QUOTE_RE = re.compile(
    r"(?:"
    r"\b(?:sales\s+team|team|manager|specialist|someone|we|they(?:'ll| will)?)\b[^.!?\n]{0,90}"
    r"\b(?:prepare|preparing|structure|put\s+together|working\s+on|follow\s+up|get\s+back\s+to\s+you|reach\s+out|send\s+(?:over|you))\b"
    r"|\b(?:follow\s+up|get\s+back\s+to\s+you|prepare)\b[^.!?\n]{0,90}"
    r"\b(?:written|line[- ]by[- ]line|itemized|full)?\s*(?:out[- ]the[- ]door|otd|quote|breakdown|numbers|pricing|worksheet)\b"
    r")",
    re.I,
)
_QUOTED_MSRP_RE = re.compile(r"(?:\bbelow\s+MSRP\b|\boff\s+MSRP\b|\btarget\s+of\b[^.!?\n]{0,50}\bMSRP\b)", re.I)


def _dealer_promises_pending_quote(reply: dict[str, Any], text: str) -> bool:
    if reply.get("reply_kind") != "ack_pending":
        return False
    if reply.get("human_check_requested") or PHONE_DEFLECT_RE.search(text):
        return False
    return bool(_DEALER_PREPARING_QUOTE_RE.search(text))


def _stage_safe_followup(profile_dir: Path, draft: dict[str, Any], drafts: list[dict[str, Any]]) -> bool:
    reply = draft.get("last_reply") or {}
    if (draft.get("status") != "sent" or draft.get("email_attempt_id") or draft.get("buyer_reply")
            or draft.get("ai_revision_note") or reply.get("automated") or reply.get("review_disposition")
            or reply.get("has_documents") or not reply.get("reply_to")
            or draft.get("followup_source_id") == reply.get("message_id")):
        return False
    text = str(reply.get("body_text") or "")
    answered = {item.get("responded_to") for item in draft.get("buyer_reply_history", [])}
    normalized = " ".join(text.casefold().split())
    if any(old.get("message_id") in answered and " ".join(str(old.get("body_text") or "").casefold().split()) == normalized
           for old in draft.get("reply_history", [])):
        return False
    if not text.strip() or reply.get("prompt_injection_detected") or _dealer_promises_pending_quote(reply, text) or re.search(r"\b(?:sold|no longer available|attached|deposit|reserve|quote sheet|price point)\b", text, re.I):
        return False
    written = reply.get("reply_kind") == "written_quote"
    invitation = reply.get("reply_kind") == "phone_deflection" or re.search(r"\b(?:test drive|stop by|come in|schedule a visit)\b", text, re.I)
    clean_total = written and not _negotiation.quote_breakdown_gaps(reply)
    if written:
        if _negotiation.quote_conditions(reply) or reply.get("rebates_included_usd") or reply.get("addons_usd"):
            return False
        if clean_total and _comparable_written_otd(profile_dir, draft, drafts, reply) is None:
            return False
    elif reply.get("reply_kind") == "payment_only":
        if any(old.get("reply_kind") == "payment_only" and old.get("message_id") in answered for old in draft.get("reply_history", [])):
            return False
    elif invitation:
        prior = _outbound_thread_text(draft)
        earlier = [str(old.get("body_text") or "") for old in draft.get("reply_history", []) if old.get("message_id") != reply["message_id"]]
        earlier_text = "\n".join(earlier)
        has_new_vin = any(vin not in earlier_text for vin in VIN_RE.findall(text))
        newly_available = _confirms_availability(text) and not any(_confirms_availability(message) for message in earlier)
        sticker = re.compile(r"\b(?:MSRP|sticker price)\b", re.I)
        new_sticker = sticker.search(text) and not sticker.search(earlier_text)
        already_requested = re.search(r"\b(?:quote|pric(?:e|ing)|out[- ]the[- ]door|email only)\b", prior, re.I)
        if not (has_new_vin or newly_available or new_sticker) and already_requested:
            return False
    else:
        return False
    subject, body, strategy = compose_followup_draft(profile_dir, draft, drafts, allow_counter=clean_total)
    draft.update(subject=subject, body=body, strategy=strategy, status="draft", approved=False,
                 review_ready_at=datetime.now(UTC).isoformat(), to_email=reply["reply_to"], reply_to_message_id=reply["message_id"],
                 followup_source_id=reply["message_id"], attachments=[])
    return True


def _comparable_written_otd(
    profile_dir: Path, draft: dict[str, Any], all_drafts: list[dict[str, Any]], reply: dict[str, Any],
) -> float | None:
    listings = _load_listings(profile_dir)
    own_ids = _draft_listing_ids(draft)
    wanted = [listings.get(lid, {}) for lid in own_ids]
    if reply.get("vin"):
        wanted = [row for row in wanted if str(row.get("vin") or "").upper() == str(reply["vin"]).upper()]
    if len(wanted) != 1 or not _negotiation.comparable_quote(reply, wanted[0]):
        return None
    own = wanted[0]
    dealer = " ".join(str(own["dealer_name"]).casefold().split())
    same_store = set(own_ids)
    for item in all_drafts:
        if " ".join(str(item.get("dealer_name") or "").casefold().split()) == dealer:
            same_store.update(_draft_listing_ids(item))
    others = {lid: row for lid, row in listings.items() if lid not in same_store
              and str(row.get("vin") or "").strip().upper() != own["vin"].strip().upper()
              and " ".join(str(row.get("dealer_name") or "").casefold().split()) != dealer}
    quotes = _negotiation.latest_quotes(_load_quotes_toml(profile_dir))
    matching = _negotiation.quote_standings(quotes, others).get((own["year"], own["trim_id"]), [])
    return float(quotes[matching[0]]["quoted_otd_usd"]) if matching else None


def _quote_amount(amount: float) -> str:
    return f"${amount:,.0f}" if amount.is_integer() else f"${amount:,.2f}"


def compose_followup_draft(
    profile_dir: Path,
    draft: dict[str, Any],
    all_drafts: list[dict[str, Any]],
    *, allow_counter: bool = True,
) -> tuple[str, str, str]:
    """Build a competitive Round 2 counter-offer or email-only OTD follow-up from live quotes/benchmarks."""
    contact = load_contact_profile(profile_dir)
    if draft.get("buyer_reply"):
        raise ValueError("You already replied to this email. Wait for the dealer's next update before drafting again.")
    full_name = f"{contact.get('first_name', '')} {contact.get('last_name', '')}".strip() or "[Your Name]"
    signoff = f"Best,\n{full_name}"
    email_only = "Please send quotes and updates over email only. I won't respond to calls or texts."
    quote_zip = f" for ZIP {contact['home_zip']}" if contact.get("home_zip") else ""
    last_reply = draft.get("last_reply") or {}
    thread_text = str(last_reply.get("body_text") or last_reply.get("snippet") or "")
    graduate = ""
    preferences = profile_dir / "preferences.toml"
    thread = "\n".join([_outbound_thread_text(draft), thread_text, *(str(reply.get("body_text") or "") for reply in draft.get("reply_history", []))])
    if preferences.exists() and not re.search(r"\b(?:recent|college)\s+grad(?:uate)?\b|\bgrad(?:uate)?\s+(?:rebate|incentive|program)\b", thread, re.I):
        with preferences.open("rb") as stream:
            buyer = tomllib.load(stream).get("buyer", {})
        if buyer.get("recent_college_graduate") and buyer.get("ask_about_college_grad_rebates"):
            graduate = ("I'm a recent college graduate. Please show any graduate rebate separately, including whether it "
                        "requires dealer financing and can be combined with other incentives.\n\n")

    dealer_name = str(draft.get("dealer_name") or "Sales Team")
    reply_kind = str(last_reply.get("reply_kind", ""))
    reply_subj = str(last_reply.get("subject") or draft.get("subject") or "OTD Quote Follow-Up")
    subj = reply_subj if reply_subj.lower().startswith("re:") else f"Re: {reply_subj}"

    phone_requested = reply_kind == "phone_deflection" or bool(PHONE_DEFLECT_RE.search(thread_text))
    dealer_otd = float(last_reply.get("quoted_otd_usd") or 0.0)
    gaps = _negotiation.quote_breakdown_gaps(last_reply)
    invited_to_visit = re.search(r"\b(?:test drive|stop by|come in|schedule a visit|set up (?:a|an) (?:visit|appointment)|what day(?: and time)? (?:works|would work))\b", thread_text, re.I)
    visit_line = "I'm comparing written out-the-door prices before scheduling a visit.\n\n" if invited_to_visit else ""

    if reply_kind == "human_verification" or last_reply.get("human_check_requested"):
        body = (
            f"Hi {dealer_name} Team,\n\n"
            f"I'm a real local buyer comparing written out-the-door quotes this week{quote_zip}, not an AI program or bot. "
            f"I write and approve my own emails and track dealer offers myself.\n\n"
            f"If you need a quick phone check-in just to confirm I'm a real person, that's fine (let me know a direct line "
            f"or confirm you want me to call), but I'm not spending time negotiating over the phone at this stage because I'm "
            f"in contact with many dealerships right now. Once I receive serious written quotes by email, I'll move forward "
            f"with calls and in-person visits.\n\n"
            f"After a quick verification call, please email your itemized out-the-door breakdown{quote_zip}.\n\n"
            f"{signoff}\n"
        )
        return subj, body, "human_verification_boundary"

    if reply_kind == "phone_deflection":
        thanks = "Thanks for confirming it's available. " if _confirms_availability(thread_text) else ""
        body = (
            f"Hi {dealer_name} Team,\n\n"
            f"{thanks}I don't have a written total to compare yet. "
            f"Could you send the itemized out-the-door price{quote_zip} over email instead of calling or texting?\n\n"
            f"{graduate}{visit_line}{signoff}\n"
        )
        return subj, body, "email_only_followup"

    competing_otd = _comparable_written_otd(profile_dir, draft, all_drafts, last_reply) if allow_counter else None
    if reply_kind == "payment_only":
        counter = ("I'd like to compare the out-the-door price before discussing payments. Please email the selling price, "
                   "each fee, any rebates or add-ons, and tax, title and registration.")
        strategy = "payment_clarification"
    elif competing_otd is not None and 0 < dealer_otd <= competing_otd:
        counter = "Thanks for sending the quote. Please email the buyer's order so I can verify the full terms."
        strategy = "quote_confirmation"
    elif competing_otd is not None:
        amount = _quote_amount(competing_otd)
        counter = (f"If you can beat {amount} out the door without optional add-ons, I'm ready to move forward quickly. "
                   "That's a written offer on the same trim and model year. Please email your itemized total.")
        strategy = "round2_counter"
    elif dealer_otd > 0:
        if gaps == ["line items do not add to the quoted total"]:
            counter = "Thanks for the breakdown. The line items don't add up to the quoted total. Could you confirm which line needs correcting?"
        elif gaps:
            counter = f"Thanks for sending your quote. Could you confirm the missing line items: {', '.join(gaps)}?"
        else:
            counter = "Thanks for the itemized quote. How long is the written offer valid?"
        strategy = "quote_clarification"
    elif last_reply.get("quoted_selling_price_usd"):
        counter = "Thanks for the selling price quote. Could you confirm the out-the-door total?"
        if gaps[1:]:
            counter += f" I'm missing these line items: {', '.join(gaps[1:])}."
        strategy = "quote_clarification"
    else:
        cleaned_msrp_text = _QUOTED_MSRP_RE.sub("", thread_text)
        if re.search(r"\b(?:MSRP|sticker price)\b", cleaned_msrp_text, re.I):
            counter = "Thanks for the sticker price. Could you itemize the taxes and fees so I can see what I'd actually pay?"
        else:
            counter = "I don't have a written total to compare yet. Could you send the itemized out-the-door price?"
        strategy = "quote_request"

    phone_line = f"{email_only}\n\n" if phone_requested or draft.get("required_phone_shared") else ""
    body = (
        f"Hi {dealer_name} Team,\n\n"
        f"{counter}\n\n"
        f"{graduate}{visit_line}{phone_line}"
        f"{signoff}\n"
    )
    return subj, body, strategy


def _cmd_quote_files(args: argparse.Namespace) -> int:
    drafts_dir = args.drafts_dir or _default_drafts_dir(args.profile_dir)
    chosen = []
    for _, draft in load_drafts(drafts_dir):
        if args.listing_id and draft.get("listing_id") not in args.listing_id:
            continue
        for reply in draft.get("reply_history", []):
            if reply.get("message_id"):
                chosen.append((reply["message_id"], draft["listing_id"]))
    if not chosen:
        raise ValueError("No matched dealer replies. Check replies first.")
    cfg = json.loads(mail_config_path(args.profile_dir).read_text(encoding="utf-8"))
    with imaplib.IMAP4_SSL(cfg["imap_host"], int(cfg["imap_port"]), ssl_context=ssl_context(), timeout=15) as mailbox:
        mailbox.login(cfg["email"], cfg["password"])
        inbox = _read_mail_folder(mailbox, "INBOX")
    messages = {str(m.get("Message-ID", "")).strip(): m for m in inbox}
    root = drafts_dir.parent / "quote_files"
    totals = {"saved": 0, "text": 0, "unavailable": 0}
    for msg_id, lid in chosen:
        message = messages.get(msg_id)
        if not message or not re.fullmatch(r"[a-zA-Z0-9_-]+", lid):
            continue
        result = _quote_files.collect_quote_documents(message, root / lid)
        for key, value in result.items():
            totals[key] += value
    sys.stdout.write(f"Saved {totals['saved']} quote document(s); extracted text from {totals['text']}; {totals['unavailable']} link(s) need manual access. Files: {root}\n")
    return 0


def _cmd_attach(args: argparse.Namespace) -> int:
    path, draft = _attachment_draft(args.drafts_dir, args.listing_id, writable=True)
    if args.file.stat().st_size > _quote_files.ATTACHMENT_LIMIT:
        raise ValueError("Each attachment must be 8 MB or smaller.")
    _quote_files.add_email_attachment(args.drafts_dir, draft, args.file.name, args.file.read_bytes())
    save_draft(path, draft)
    sys.stdout.write(f"Attached {args.file.name}. Draft is unapproved.\n")
    return 0


def _attachment_draft(drafts_dir: Path, listing_id: str, *, writable: bool = False) -> tuple[Path, dict[str, Any]]:
    for path, draft in load_drafts(drafts_dir):
        if draft.get("listing_id") != listing_id:
            continue
        if writable and (not str(draft.get("to_email") or "").strip() or draft.get("status") in {"sent", "skipped"} or draft.get("email_attempt_id")):
            raise ValueError("Attachments can only be changed on an unsent email draft.")
        return path, draft
    raise ValueError("No draft matches the attachment request.")


def _cmd_check_replies(args: argparse.Namespace) -> int:
    drafts_dir = getattr(args, "drafts_dir", None) or _default_drafts_dir(args.profile_dir)
    summary = sync_inbox_replies(args.profile_dir, drafts_dir)
    neg = summary["negotiation"]
    sys.stdout.write(
        f"Checked Sent and inbox. Matched {summary['buyer_replies_matched']} buyer reply/replies and {summary['matched']} new dealer email(s), "
        f"logged {summary['quotes_logged']} written quote(s) and staged {summary['staged']} unapproved draft(s). "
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


REVIEW_WINDOW_TITLE = "CarFinder Quote Outreach"


def _review_window_title(port: int) -> str:
    return f"{REVIEW_WINDOW_TITLE} ({port})"


def _popen_detached(command: list[str], **kwargs: Any) -> subprocess.Popen[Any]:
    """Start a GUI or background server outside the caller's Windows job object."""
    if sys.platform != "win32":
        return subprocess.Popen(command, start_new_session=True, close_fds=True, **kwargs)
    base = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )
    breakaway = base | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
    try:
        return subprocess.Popen(command, creationflags=breakaway, close_fds=True, **kwargs)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 5:
            raise
        return subprocess.Popen(command, creationflags=base, close_fds=True, **kwargs)


def _launch_app_window(url: str) -> bool:
    browser_exe = find_chromium_executable()
    if browser_exe:
        _popen_detached(
            [browser_exe, f"--app={url}", "--window-size=1040,780"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    webbrowser.open(url)
    return False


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


def _confirmed_send_indices(
    drafts: list[tuple[Path, dict[str, Any]]], requested: Any, single: bool,
) -> list[int]:
    eligible = {str(item["listing_id"]): (index, item) for index, (_, item) in enumerate(drafts, 1)
                if item.get("status") not in {"sent", "skipped"} and str(item.get("to_email") or "").strip()
                and (single or item.get("approved"))}
    if requested is None and not single and eligible:
        return [index for index, _ in eligible.values()]
    if not isinstance(requested, list) or not requested or (single and len(requested) != 1):
        raise ValueError("No approved unsent emails selected.")
    indices = []
    for row in requested:
        match = eligible.get(str(row.get("listing_id"))) if isinstance(row, dict) else None
        if not match or match[0] in indices or any(
            row.get(field, "") != match[1].get(field, "")
            for field in ("to_email", "subject", "body", "reply_to_message_id")
        ) or row.get("attachments", []) != match[1].get("attachments", []):
            raise ValueError("A draft changed after you opened confirmation. Review it before sending again.")
        indices.append(match[0])
    return indices


class _SendBatchStopped(ValueError):
    def __init__(self, message: str, sent: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.sent = sent


def _send_selected_drafts(
    profile_dir: Path, drafts_dir: Path, indices: list[int],
    on_progress: Callable[[list[str], str], None] | None = None,
) -> list[dict[str, Any]]:
    cfg = json.loads(mail_config_path(profile_dir).read_text(encoding="utf-8"))
    drafts = load_drafts(drafts_dir)
    sent_log = profile_dir / "sent_log.local.json"
    history: list[dict[str, Any]] = json.loads(sent_log.read_text(encoding="utf-8")) if sent_log.exists() else []
    sent_listings = {entry["listing_id"] for entry in history}
    answered = {item.get("reply_to_message_id") for item in history}
    answered.update(item.get("responded_to") for _, draft in drafts for item in draft.get("buyer_reply_history", []))
    selected_replies = set()
    by_recipient: dict[str, list[tuple[Path, dict[str, Any]]]] = {}
    for idx in indices:
        path, draft = drafts[idx - 1]
        if draft.get("status") == "sent":
            continue
        if str(draft.get("ai_revision_note") or "").strip():
            raise ValueError("A selected draft still has a revision note. Resolve it before sending.")
        if draft.get("email_attempt_id"):
            raise ValueError("Delivery is unconfirmed. Check Sent before sending anything else in this thread.")
        source_id = draft.get("followup_source_id") or draft.get("reply_to_message_id")
        if (source_id and source_id in answered) or (not source_id and draft["listing_id"] in sent_listings):
            raise ValueError("This message was already sent. No duplicate was sent.")
        if source_id:
            if source_id in selected_replies:
                raise ValueError("Two drafts reply to the same email. Review them before sending.")
            selected_replies.add(source_id)
        recip_key = str(draft.get("to_email", "")).strip().lower()
        if not recip_key:
            raise ValueError("An approved draft is missing a dealer email address. No messages were sent.")
        if not draft.get("attachments") and re.search(
            r"\b(?:I(?:['\u2019]ve| have) attached|I(?:['\u2019]m| am) attaching|please see (?:the )?attached)\b", draft["body"], re.I,
        ):
            raise ValueError(f"{draft['dealer_name'] if draft.get('dealer_name') else draft['listing_id']}: "
                             "The message mentions an attachment, but no file is attached. No messages were sent.")
        group_key = f"{recip_key}|{source_id}|{idx}" if source_id else recip_key
        by_recipient.setdefault(group_key, []).append((path, draft))

    selected = [draft for group in by_recipient.values() for _, draft in group]
    if on_progress:
        on_progress([str(draft["listing_id"]) for draft in selected], "queued")
    if selected and cfg.get("imap_host"):
        sent, _ = _fetch_shop_mail(cfg, include_inbox=False)
        if any(_matching_sent_copy(draft, sent, cfg["email"]) for draft in selected):
            _apply_mail_replies(profile_dir, drafts_dir, cfg["email"], sent, [])
            raise ValueError("A selected email is already in Sent. Review your updated drafts. No duplicate was sent.")
    parts_by_group = []
    for group in by_recipient.values():
        files = {(item["id"], item["name"]): item for _, draft in group for item in draft.get("attachments", [])}
        if len(files) > 5 or sum(f["size"] for f in files.values()) > _quote_files.EMAIL_ATTACHMENT_LIMIT:
            raise ValueError("Combined email attachments exceed five files or 16 MB. Remove files before sending.")
        parts_by_group.append([(entry, _quote_files.read_email_attachment(drafts_dir, entry)) for entry in files.values()])
    newly_sent: list[dict[str, Any]] = []
    for group, parts in zip(by_recipient.values(), parts_by_group, strict=True):
        ids = [str(draft["listing_id"]) for _, draft in group]
        if on_progress:
            on_progress(ids, "sending")
        outbound = _consolidate_outbound_payload(group)
        outbound["attachment_parts"] = parts
        dealer = group[0][1].get("dealer_name", "the next dealer")
        attempt_id = email.utils.make_msgid(domain=cfg["email"].split("@")[-1])
        outbound["email_attempt_id"] = attempt_id
        for path, draft in group:
            draft["email_attempt_id"] = attempt_id
            save_draft(path, draft)
        try:
            msg_id = _send_email(cfg, outbound)
        except (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused) as exc:
            for path, draft in group:
                draft.pop("email_attempt_id", None)
                save_draft(path, draft)
            if on_progress:
                on_progress(ids, "rejected")
            raise _SendBatchStopped(f"Sending stopped: the email provider rejected the message to {dealer}.", newly_sent) from exc
        except OSError as exc:
            if on_progress:
                on_progress(ids, "unconfirmed")
            for path, draft in group:
                draft["approved"] = False
                save_draft(path, draft)
            raise _SendBatchStopped(
                f"Sending stopped: couldn't confirm the email to {dealer}. Check Sent before approving it again.", newly_sent,
            ) from exc
        now = datetime.now(UTC).isoformat()
        for path, draft in group:
            draft["status"] = "sent"
            draft["approved"] = False
            draft["sent_at"] = now
            draft["message_id"] = msg_id
            draft.pop("email_attempt_id", None)
            source_id = draft.get("followup_source_id") or draft.get("reply_to_message_id")
            if source_id:
                reply = {"message_id": msg_id, "responded_to": source_id, "date": now,
                         "snippet": draft["body"][:650], "body_text": draft["body"]}
                draft.setdefault("buyer_reply_history", []).append(reply)
                if (draft.get("last_reply") or {}).get("message_id") == source_id:
                    draft["buyer_reply"] = reply
                draft.pop("followup_source_id", None)
                draft.pop("review_plan", None)
            save_draft(path, draft)
            entry = {
                "listing_id": draft["listing_id"],
                "vin": draft.get("vin", ""),
                "to_email": draft["to_email"],
                "subject": outbound["subject"],
                "sent_at": now,
                "message_id": msg_id,
                "reply_to_message_id": source_id or "",
                "attachments": [entry for entry, _ in parts],
            }
            history.append(entry)
            newly_sent.append(entry)
        sent_log.write_text(json.dumps(history, indent=2), encoding="utf-8")
        if on_progress:
            on_progress(ids, "sent")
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
    watching_list = sorted(queue_state.get("watching", set()))
    return {
        "running": bool(active_info or queued_list),
        "active": active_info,
        "queued": queued_list,
        "watching": watching_list,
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


def _create_review_server(
    profile_dir: Path, drafts_dir: Path, feedback_session: str = "", *, owned_window: bool = False,
) -> tuple[ThreadingHTTPServer, dict[str, Any]]:
    initial_receipts = _review_receipts(profile_dir)
    queue_state: dict[str, Any] = {
        "jobs": [],
        "active": None,
        "watching": set(),
        "opened_tabs": [],
        "results": {},
        "wakeup": threading.Event(),
        "stop_worker": threading.Event(),
    }
    inspect_state: dict[str, Any] = {
        "cache": {},
        "jobs": [],
        "active": None,
        "total": 0,
        "done": 0,
        "events": {},
        "wakeup": threading.Event(),
        "stop_worker": threading.Event(),
        "started": False,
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
        "replace_until": 0.0,
        "queue_state": queue_state,
        "inspect_state": inspect_state,
    }
    lock = threading.RLock()
    reply_check = threading.Lock()
    send_batch = threading.Lock()
    progress_lock = threading.Lock()
    send_progress: dict[str, str] = {}

    def close_opened_tabs() -> int:
        with lock:
            tabs = list(queue_state.get("opened_tabs", []))
            queue_state["opened_tabs"] = []
        if not tabs:
            return 0
        return close_browser_tabs(tabs)

    def finish_review() -> None:
        if "result" in state:
            return
        action = state["action"]
        drafts = [draft for _, draft in load_drafts(drafts_dir)]
        notes = _pending_revision_notes(drafts)
        summary = _review_summary(profile_dir, drafts, initial_receipts, action, queue_state["results"])
        with progress_lock:
            summary["email_results"] = dict(send_progress)
        if action in {"done", "request_ai_edits", "window_closed"}:
            _revisions.save_review_result(drafts_dir, feedback_session, notes, summary)
        state["result"] = summary
        close_opened_tabs()

    def complete_background() -> None:
        try:
            finish_review()
        except OSError as exc:
            sys.stderr.write(f"Could not save the review result: {exc}\n")
        state["done_event"].set()

    state["close_opened_tabs"] = close_opened_tabs
    state["finish_review"] = finish_review
    state["work_in_progress"] = lambda: send_batch.locked() or reply_check.locked()

    def update_send_progress(ids: list[str], status: str) -> None:
        with progress_lock:
            send_progress.update(dict.fromkeys(ids, status))

    def _feedback_state() -> dict[str, Any]:
        attached = _revisions.listener_is_active(feedback_session)
        hint = "" if attached or not feedback_session else "This chat is not listening yet. Use /reload in Pi to connect. Notes can still be saved."
        return {"live_feedback": attached, "feedback_status": hint}

    def _mark_form_submitted(
        listing_id: str,
        filled_fields: list[dict[str, Any]],
        *,
        approved_flag: bool = True,
    ) -> dict[str, Any] | None:
        with lock:
            latest = load_drafts(drafts_dir)
            cur_match = next(((p, d) for p, d in latest if d.get("listing_id") == listing_id), None)
            if cur_match is None:
                return None
            c_path, c_draft = cur_match
            c_draft["status"] = "sent"
            c_draft["approved"] = approved_flag
            c_draft["sent_at"] = datetime.now(UTC).isoformat()
            c_draft.pop("form_block_reason", None)
            if filled_fields:
                c_draft["required_phone_shared"] = any(
                    field.get("role") == "phone" and field.get("required") and field.get("value")
                    for field in filled_fields
                )
            save_draft(c_path, c_draft)
            _record_sent_receipt(profile_dir, c_draft)
            return c_draft

    def _record_form_block_reason(listing_id: str, res: dict[str, Any]) -> None:
        reason = "access_denied" if res.get("access_denied") else "captcha" if res.get("has_captcha") else ""
        if not reason:
            return
        with lock:
            latest = load_drafts(drafts_dir)
            cur_match = next(((p, d) for p, d in latest if d.get("listing_id") == listing_id), None)
            if cur_match is None:
                return
            c_path, c_draft = cur_match
            if c_draft.get("status") != "sent" and c_draft.get("form_block_reason") != reason:
                c_draft["form_block_reason"] = reason
                save_draft(c_path, c_draft)

    def _start_manual_watcher(
        listing_id: str,
        dealer_name: str,
        target_url: str,
        ws_url: str,
        already_filled: bool,
        consent_ack: bool,
        *,
        background_tab: bool = False,
    ) -> None:
        if not ws_url or not listing_id:
            return
        with lock:
            if listing_id in queue_state["watching"]:
                return
            queue_state["watching"].add(listing_id)

        def _watch() -> None:
            try:
                with lock:
                    latest = load_drafts(drafts_dir)
                    contact = load_contact_profile(profile_dir)
                    cur_match = next(((p, d) for p, d in latest if d.get("listing_id") == listing_id), None)
                if cur_match is None or cur_match[1].get("status") == "sent":
                    return
                outcome = watch_manual_form_submission(
                    ws_url,
                    target_url,
                    cur_match[1],
                    contact,
                    already_filled=already_filled,
                    consent_acknowledged=consent_ack,
                    background_tab=background_tab,
                    stop_event=queue_state["stop_worker"],
                )
                if outcome.get("submitted"):
                    _mark_form_submitted(listing_id, [], approved_flag=True)
                    with lock:
                        queue_state["results"][listing_id] = {
                            "status": "sent",
                            "submitted": True,
                            "closed": False,
                            "has_captcha": False,
                            "access_denied": False,
                            "timed_out": False,
                            "cancelled": False,
                            "message": f"Detected confirmation on {dealer_name} in your browser and marked Sent.",
                            "finished_at": time.time(),
                        }
                elif outcome.get("closed"):
                    with lock:
                        if listing_id not in queue_state["results"] or queue_state["results"][listing_id].get("status") != "sent":
                            queue_state["results"][listing_id] = {
                                "status": "closed",
                                "submitted": False,
                                "closed": True,
                                "has_captcha": False,
                                "access_denied": False,
                                "timed_out": False,
                                "cancelled": False,
                                "message": f"Browser tab closed for {dealer_name} without confirming submission.",
                                "finished_at": time.time(),
                            }
            finally:
                with lock:
                    queue_state["watching"].discard(listing_id)

        threading.Thread(target=_watch, daemon=True).start()

    def _inspect_sig(draft: dict[str, Any], contact: dict[str, Any]) -> str:
        return "|".join([
            str(contact.get("first_name", "")),
            str(contact.get("last_name", "")),
            str(contact.get("email", "")),
            str(contact.get("phone", "")),
            str(bool(contact.get("omit_phone_in_text"))),
            str(bool(contact.get("phone_only_if_required"))),
            str(draft.get("form_block_reason", "")),
            str(len(str(draft.get("body", "")))),
            resolve_form_url(draft),
        ])

    def _inspect_snapshot_locked() -> tuple[dict[str, Any], dict[str, Any]]:
        previews = {
            lid: entry["preview"]
            for lid, entry in inspect_state["cache"].items()
            if isinstance(entry, dict) and entry.get("preview")
        }
        running = bool(inspect_state["active"] or inspect_state["jobs"])
        status = {
            "running": running,
            "active": inspect_state["active"],
            "total": int(inspect_state["total"]),
            "done": int(inspect_state["done"]),
        }
        return previews, status

    def _enqueue_background_inspections(priority_ids: list[str] | None = None, force: bool = False) -> None:
        with lock:
            drafts = [item[1] for item in load_drafts(drafts_dir)]
            contact = load_contact_profile(profile_dir)
            if force:
                inspect_state["cache"].clear()
            targets = [
                d for d in drafts
                if not str(d.get("to_email", "")).strip() and d.get("status") not in ("sent", "skipped")
            ]
            priority_set = [str(lid) for lid in (priority_ids or []) if lid]
            pending: list[str] = []
            for d in targets:
                lid = str(d.get("listing_id", "")).strip()
                if not lid:
                    continue
                sig = _inspect_sig(d, contact)
                cached = inspect_state["cache"].get(lid)
                if not force and isinstance(cached, dict) and cached.get("sig") == sig:
                    continue
                if lid != inspect_state["active"] and lid not in inspect_state["jobs"]:
                    pending.append(lid)
            ordered = [lid for lid in priority_set if lid in pending] + [lid for lid in pending if lid not in priority_set]
            if ordered:
                existing_front = [lid for lid in ordered if lid in priority_set]
                rest = [lid for lid in ordered if lid not in priority_set]
                inspect_state["jobs"] = existing_front + [j for j in inspect_state["jobs"] if j not in existing_front] + rest
                inspect_state["total"] = len(targets)
                inspect_state["done"] = sum(
                    1 for d in targets
                    if str(d.get("listing_id", "")) in inspect_state["cache"]
                )
                inspect_state["wakeup"].set()

    def _run_inspect_worker() -> None:
        while not inspect_state["stop_worker"].is_set():
            with lock:
                next_lid = inspect_state["jobs"].pop(0) if inspect_state["jobs"] else None
                if next_lid is not None:
                    inspect_state["active"] = next_lid
                    inspect_state["events"].setdefault(next_lid, threading.Event()).clear()
            if next_lid is None:
                inspect_state["wakeup"].wait(timeout=0.5)
                inspect_state["wakeup"].clear()
                continue
            try:
                with lock:
                    drafts = [item[1] for item in load_drafts(drafts_dir)]
                    contact = load_contact_profile(profile_dir)
                    draft = next((d for d in drafts if d.get("listing_id") == next_lid), None)
                if draft is not None and not str(draft.get("to_email", "")).strip() and draft.get("status") not in ("sent", "skipped"):
                    sig = _inspect_sig(draft, contact)
                    preview = inspect_contact_form(draft, contact)
                    with lock:
                        inspect_state["cache"][next_lid] = {"sig": sig, "preview": preview}
                        inspect_state["done"] = int(inspect_state["done"]) + 1
            except (OSError, RuntimeError, ValueError, urllib.error.URLError) as exc:
                with lock:
                    inspect_state["cache"][next_lid] = {
                        "sig": "",
                        "preview": {
                            "status": "error",
                            "badge": "Check Failed",
                            "form_url": "",
                            "has_captcha": False,
                            "note": str(exc),
                            "fields": [],
                            "missing_required_fields": [],
                            "adjusted_fields": [],
                            "over_limit_fields": [],
                            "ready_to_fill": False,
                        },
                    }
                    inspect_state["done"] = int(inspect_state["done"]) + 1
            finally:
                with lock:
                    evt = inspect_state["events"].get(next_lid)
                    if evt is not None:
                        evt.set()
                    inspect_state["active"] = None

    inspect_worker = threading.Thread(target=_run_inspect_worker, daemon=True)
    inspect_worker.start()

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
                            complete_background()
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
                try:
                    res = fill_contact_form_in_browser(
                        next_job["form_url"], draft, contact, find_chromium_executable(), submit=True,
                        consent_acknowledged=bool(next_job.get("consent_acknowledged", False)),
                        cancel_event=next_job["cancel_event"], max_duration_s=42.0,
                    )
                except (OSError, RuntimeError, ValueError):
                    res = {"submitted": False, "message": "The browser stopped before confirming the form. Check with the dealer before retrying."}
                if res.get("submitted"):
                    _mark_form_submitted(listing_id, list(res.get("filled_fields", [])), approved_flag=True)
                else:
                    _record_form_block_reason(listing_id, res)

            with lock:
                queue_state["results"][listing_id] = {
                    "status": (
                        "sent"
                        if res.get("submitted")
                        else "cancelled"
                        if res.get("cancelled")
                        else "blocked"
                        if res.get("access_denied")
                        else "captcha"
                        if res.get("has_captcha")
                        else "timeout"
                        if res.get("timed_out")
                        else "failed"
                    ),
                    "submitted": bool(res.get("submitted")),
                    "has_captcha": bool(res.get("has_captcha")),
                    "access_denied": bool(res.get("access_denied")),
                    "timed_out": bool(res.get("timed_out")),
                    "cancelled": bool(res.get("cancelled")),
                    "message": str(res.get("message", "")),
                    "finished_at": time.time(),
                }
                queue_state["active"] = None
                if state["continue_in_background"] and not queue_state["jobs"]:
                    complete_background()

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
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            self._send_bytes(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= 12 * 1024 * 1024:
                raise ValueError("The request is too large.")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            route = self.path.split("?")[0]
            if route == "/":
                with lock:
                    state["seen_client"] = True
                    state["last_ping"] = time.monotonic()
                    drafts = [item[1] for item in load_drafts(drafts_dir)]
                    account = _safe_account_summary(profile_dir)
                    contact = load_contact_profile(profile_dir)
                    queue = _queue_snapshot(queue_state)
                    negotiation = build_negotiation_state(profile_dir, drafts_dir)
                initial_json = json.dumps(
                    {"account": account, "contact": contact, "drafts": drafts, "queue": queue, "negotiation": negotiation, **_feedback_state()}
                ).replace("</", "<\\/")
                html_bytes = _load_ui_asset("outreach_ui.html").decode("utf-8").replace(
                    '<script id="initial-state" type="application/json">{}</script>',
                    f'<script id="initial-state" type="application/json">{initial_json}</script>',
                )
                if owned_window:
                    html_bytes = html_bytes.replace(f"<title>{REVIEW_WINDOW_TITLE}</title>", f"<title>{_review_window_title(self.server.server_port)}</title>")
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
                    previous_feedback: dict[str, Any] | None = None
                    last_replacement = 0.0
                    while not state["done_event"].wait(timeout=0.5):
                        if state["window_closed_only"]:
                            break
                        replacement = state["replace_until"]
                        if replacement > time.monotonic() and replacement != last_replacement:
                            self.wfile.write(b"event: replace\ndata: 1\n\n")
                            last_replacement = replacement
                        feedback = _feedback_state()
                        if feedback != previous_feedback:
                            self.wfile.write(f"event: feedback\ndata: {json.dumps(feedback)}\n\n".encode("utf-8"))
                            previous_feedback = feedback
                        else:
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
                    {"ok": True, "closing": bool(state["closing"] or state["window_closed_only"]), **_feedback_state()},
                )
                return
            if route == "/api/attachments":
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                listing_id = query.get("listing_id", [""])[0]
                ident = query.get("file", [""])[0]
                try:
                    with lock:
                        _, draft = _attachment_draft(drafts_dir, listing_id)
                        outgoing = draft.get("attachments", [])
                        received = _quote_files.received_documents(drafts_dir, listing_id)
                        if not ident:
                            self._send_json(HTTPStatus.OK, {"received": [p.name for p in received]})
                            return
                        upload = next((item for item in outgoing if item["id"] == ident), None)
                        document = next((p for p in received if p.name == ident), None)
                        if upload:
                            raw = _quote_files.read_email_attachment(drafts_dir, upload)
                            mime = upload["type"]
                        elif document:
                            raw = document.read_bytes()
                            mime = _quote_files.ATTACHMENT_TYPES[document.suffix]
                        else:
                            raise ValueError("Attachment not found for this draft.")
                    self._send_bytes(HTTPStatus.OK, mime if mime != "text/plain" else "text/plain; charset=utf-8", raw)
                except (ValueError, OSError, KeyError) as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                return
            if route == "/api/send-progress":
                with progress_lock:
                    progress = dict(send_progress)
                self._send_json(HTTPStatus.OK, {"items": progress, "running": send_batch.locked()})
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
                    form_previews, inspect_status = _inspect_snapshot_locked()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "account": account,
                        "contact": contact,
                        "drafts": drafts,
                        "queue": queue,
                        "negotiation": negotiation,
                        "form_previews": form_previews,
                        "inspect_status": inspect_status,
                        **_feedback_state(),
                    },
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

                if route == "/api/attachments":
                    if self.headers.get_content_type() != "application/json":
                        raise ValueError("Attachment changes must come from the review window.")
                    with lock:
                        path, draft = _attachment_draft(drafts_dir, str(body["listing_id"]), writable=True)
                        if body.get("remove"):
                            files = draft.get("attachments", [])
                            kept = [item for item in files if item["id"] != body["remove"]]
                            if len(kept) == len(files):
                                raise ValueError("That file is not attached to this draft.")
                            draft.update(attachments=kept, approved=False)
                        else:
                            raw = base64.b64decode(str(body["content"]), validate=True)
                            _quote_files.add_email_attachment(drafts_dir, draft, str(body["filename"]), raw)
                        save_draft(path, draft)
                    self._send_json(HTTPStatus.OK, {"draft": draft})
                    return

                if route == "/api/draft/update":
                    with lock:
                        drafts = load_drafts(drafts_dir)
                        idx = int(body["index"])
                        path, draft = drafts[idx]
                        expected_lid = str(body.get("listing_id", "")).strip()
                        if expected_lid and expected_lid != str(draft.get("listing_id", "")).strip():
                            raise ValueError("Draft selection changed; skipped saving onto wrong dealer.")
                        if draft.get("status") == "sent" and draft.get("message_id") and (
                            body.get("status", "sent") != "sent"
                            or any(key in body and body[key] != draft.get(key, "") for key in ("to_email", "subject", "body"))
                        ):
                            raise ValueError("This draft is already sent. Open the latest draft state before editing.")
                        for key in ("to_email", "subject", "body", "ai_revision_note", "status"):
                            if key in body:
                                draft[key] = body[key]
                        if "approved" in body:
                            draft["approved"] = bool(body["approved"])
                        if str(draft.get("ai_revision_note") or "").strip() and draft.get("status") != "sent":
                            draft["approved"] = False
                        if draft.get("status") == "sent":
                            draft["sent_at"] = draft.get("sent_at") or datetime.now(UTC).isoformat()
                            draft.pop("form_block_reason", None)
                            _record_sent_receipt(profile_dir, draft)
                            if draft.get("listing_id"):
                                lid = str(draft["listing_id"])
                                queue_state["watching"].discard(lid)
                                if lid in queue_state["results"]:
                                    queue_state["results"][lid] = {
                                        "status": "sent",
                                        "submitted": True,
                                        "has_captcha": False,
                                        "access_denied": False,
                                        "timed_out": False,
                                        "cancelled": False,
                                        "message": "Marked as sent manually.",
                                        "finished_at": time.time(),
                                    }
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
                    if not reply_check.acquire(blocking=False):
                        self._send_json(HTTPStatus.CONFLICT, {"error": "A reply check is already running in another window."})
                        return
                    try:
                        res = sync_inbox_replies(profile_dir, drafts_dir, lock)
                    finally:
                        reply_check.release()
                    neg = res["negotiation"]
                    count = res["matched"]
                    msg = f"Sent and inbox checked. {count} new dealer {'reply' if count == 1 else 'replies'}."
                    staged = res["staged"]
                    if staged:
                        msg += f" {staged} {'draft' if staged == 1 else 'drafts'} ready to review."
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

                if route == "/api/form/inspect":
                    with lock:
                        drafts = load_drafts(drafts_dir)
                        idx = int(body["index"])
                        _, draft = drafts[idx]
                        contact = load_contact_profile(profile_dir)
                        lid = str(draft.get("listing_id", "")).strip()
                        sig = _inspect_sig(draft, contact)
                        cached = inspect_state["cache"].get(lid)
                        wait_event = inspect_state["events"].get(lid) if inspect_state["active"] == lid else None
                        if lid in inspect_state["jobs"]:
                            inspect_state["jobs"].remove(lid)
                    if isinstance(cached, dict) and cached.get("sig") == sig:
                        self._send_json(HTTPStatus.OK, {"form_preview": cached["preview"]})
                        return
                    if wait_event is not None:
                        wait_event.wait(timeout=35.0)
                        with lock:
                            cached = inspect_state["cache"].get(lid)
                        if isinstance(cached, dict) and cached.get("sig") == sig:
                            self._send_json(HTTPStatus.OK, {"form_preview": cached["preview"]})
                            return
                    preview = inspect_contact_form(draft, contact)
                    with lock:
                        if lid:
                            inspect_state["cache"][lid] = {"sig": sig, "preview": preview}
                    self._send_json(HTTPStatus.OK, {"form_preview": preview})
                    return

                if route == "/api/form/inspect-start":
                    priority_ids = [str(item) for item in (body.get("priority_ids") or []) if item]
                    force = bool(body.get("force", False))
                    _enqueue_background_inspections(priority_ids=priority_ids, force=force)
                    with lock:
                        form_previews, inspect_status = _inspect_snapshot_locked()
                    self._send_json(HTTPStatus.OK, {"ok": True, "form_previews": form_previews, "inspect_status": inspect_status})
                    return

                if route == "/api/form/inspect-all":
                    with lock:
                        drafts = [item[1] for item in load_drafts(drafts_dir)]
                        contact = load_contact_profile(profile_dir)
                    batch = inspect_all_contact_forms(drafts, contact)
                    with lock:
                        for lid, preview in (batch.get("results") or {}).items():
                            draft = next((d for d in drafts if d.get("listing_id") == lid), None)
                            if draft is not None:
                                inspect_state["cache"][lid] = {"sig": _inspect_sig(draft, contact), "preview": preview}
                    self._send_json(HTTPStatus.OK, batch)
                    return

                if route == "/api/form/open-manual-batch":
                    limit = max(1, min(10, int(body.get("limit", 5))))
                    requested_ids = [str(item) for item in (body.get("listing_ids") or []) if item]
                    with lock:
                        drafts = [item[1] for item in load_drafts(drafts_dir)]
                        watching_now = set(queue_state.get("watching", set()))
                        active_lid = queue_state["active"]["listing_id"] if isinstance(queue_state.get("active"), dict) else ""
                        queued_lids = {item["listing_id"] for item in queue_state.get("jobs", [])}
                        closed_lids = {
                            lid for lid, res in (queue_state.get("results") or {}).items()
                            if isinstance(res, dict) and res.get("status") == "closed"
                        }
                    candidates = [
                        d for d in drafts
                        if not str(d.get("to_email", "")).strip()
                        and d.get("status") not in ("sent", "skipped")
                        and str(d.get("listing_id", "")) not in watching_now
                        and str(d.get("listing_id", "")) != active_lid
                        and str(d.get("listing_id", "")) not in queued_lids
                        and (str(d.get("listing_id", "")) in requested_ids or str(d.get("listing_id", "")) not in closed_lids)
                    ]
                    if requested_ids:
                        by_lid = {str(d.get("listing_id", "")): d for d in candidates}
                        ordered = [by_lid[lid] for lid in requested_ids if lid in by_lid]
                        ordered.extend(d for d in candidates if str(d.get("listing_id", "")) not in requested_ids)
                        candidates = ordered
                    targets = []
                    for d in candidates:
                        url = resolve_form_url(d)
                        if url.startswith("https://"):
                            targets.append({
                                "listing_id": str(d.get("listing_id", "")),
                                "dealer_name": str(d.get("dealer_name") or d.get("listing_id") or "Dealer"),
                                "form_url": url,
                            })
                        if len(targets) >= limit:
                            break
                    if not targets:
                        raise ValueError("No remaining unsubmitted contact forms to open.")
                    opened_tabs = open_manual_batch_tabs(targets, find_chromium_executable())
                    with lock:
                        for tab in opened_tabs:
                            ws_tab = str(tab.get("ws_url", "") or "")
                            if ws_tab and ws_tab not in queue_state["opened_tabs"]:
                                queue_state["opened_tabs"].append(ws_tab)
                    for tab in opened_tabs:
                        if tab.get("ws_url"):
                            _start_manual_watcher(
                                tab["listing_id"],
                                tab["dealer_name"],
                                tab["form_url"],
                                tab["ws_url"],
                                False,
                                False,
                                background_tab=True,
                            )
                    with lock:
                        queue = _queue_snapshot(queue_state)
                    remaining = max(0, len([d for d in candidates if resolve_form_url(d).startswith("https://")]) - len(opened_tabs))
                    opened_names = ", ".join(tab["dealer_name"] for tab in opened_tabs)
                    msg = f"Opened {len(opened_tabs)} form tab(s) in Chrome ({opened_names}). Auto-filling in the background; click Submit on each, then open the next batch ({remaining} left)."
                    self._send_json(HTTPStatus.OK, {"ok": True, "opened": opened_tabs, "remaining": remaining, "queue": queue, "message": msg})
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
                        max_duration_s=42.0 if want_submit else 12.0,
                    )
                    ws_url = str(result.pop("ws_url", "") or "")
                    already_filled = bool(result.pop("already_filled", False))
                    if result.get("submitted"):
                        updated = _mark_form_submitted(
                            str(draft.get("listing_id", "")),
                            list(result.get("filled_fields", [])),
                            approved_flag=True,
                        )
                        if updated is not None:
                            draft = updated
                    else:
                        _record_form_block_reason(str(draft.get("listing_id", "")), result)
                        if not want_submit and ws_url:
                            with lock:
                                if ws_url not in queue_state["opened_tabs"]:
                                    queue_state["opened_tabs"].append(ws_url)
                            _start_manual_watcher(
                                str(draft.get("listing_id", "")),
                                str(draft.get("dealer_name") or draft.get("listing_id", "")),
                                target_url,
                                ws_url,
                                already_filled,
                                consent_ack,
                            )
                    result["draft"] = draft
                    result["watching"] = sorted(queue_state.get("watching", set()))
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
                        ws_tab = str(res.get("ws_url", "") or "")
                        if ws_tab:
                            with lock:
                                if ws_tab not in queue_state["opened_tabs"]:
                                    queue_state["opened_tabs"].append(ws_tab)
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
                            is_followup = bool(draft.get("followup_source_id") or draft.get("reply_to_message_id"))
                            has_note = bool(str(draft.get("ai_revision_note") or "").strip())
                            if draft.get("status") != "sent" and (has_email or not any_email) and not is_followup and not has_note:
                                draft["approved"] = True
                                draft["status"] = "draft"
                                save_draft(path, draft)
                            updated.append(draft)
                    self._send_json(HTTPStatus.OK, {"drafts": updated})
                    return

                if route == "/api/send-approved":
                    if not send_batch.acquire(blocking=False):
                        raise ValueError("Another send is already running.")
                    try:
                        with progress_lock:
                            send_progress.clear()
                        with lock:
                            drafts = load_drafts(drafts_dir)
                            requested = body.get("drafts")
                            single = body.get("approve_and_send") is True
                            pick_indices = _confirmed_send_indices(drafts, requested, single)
                            try:
                                sent_items = _send_selected_drafts(profile_dir, drafts_dir, pick_indices, update_send_progress)
                            except _SendBatchStopped as exc:
                                sent_items = exc.sent
                                warning = str(exc)
                            else:
                                warning = ""
                            refreshed = [item[1] for item in load_drafts(drafts_dir)]
                    finally:
                        with progress_lock:
                            for key, status in send_progress.items():
                                if status == "queued":
                                    send_progress[key] = "not sent"
                                elif status == "sending":
                                    send_progress[key] = "unconfirmed"
                            finished_items = dict(send_progress)
                        send_batch.release()
                    sent_count = len({item["message_id"] for item in sent_items})
                    emails = f"{sent_count} email{'s' if sent_count != 1 else ''}"
                    message = f"Confirmed sent: {emails}." if warning else f"Sent {emails}."
                    self._send_json(HTTPStatus.OK, {
                        "drafts": refreshed, "sent_count": sent_count, "message": message, "warning": warning,
                        "items": finished_items,
                    })
                    return

                if route == "/api/replace":
                    if self.headers.get_content_type() != "application/json":
                        raise ValueError("Review replacement requires a local review request.")
                    if send_batch.locked():
                        raise ValueError("Wait for the current email send to finish before reopening review.")
                    with lock:
                        if queue_state["active"] or queue_state["jobs"]:
                            raise ValueError("Wait for the current form submissions to finish before reopening review.")
                        if state["active_streams"]:
                            state["replace_until"] = time.monotonic() + 7
                        else:
                            state["closing"] = True
                            state["done_event"].set()
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if route in ("/api/finish", "/api/shutdown"):
                    if send_batch.locked():
                        raise ValueError("Email is still sending. Wait for the results before closing review.")
                    if reply_check.locked():
                        raise ValueError("Wait for the current reply check before closing review.")
                    bg_mode = str(body.get("background", ""))
                    action = str(body.get("action", "done")) if route == "/api/finish" else "shutdown"
                    if action not in {"done", "request_ai_edits", "replaced", "shutdown"}:
                        raise ValueError("Unknown review close action.")
                    with lock:
                        if action == "request_ai_edits" and not _pending_revision_notes([draft for _, draft in load_drafts(drafts_dir)]):
                            raise ValueError("Add a revision note before sending it to review.")
                        pending = bool(queue_state["active"] or queue_state["jobs"])
                        if pending and bg_mode not in {"cancel", "continue"} and route == "/api/finish":
                            raise ValueError("Choose whether to finish the queued forms or cancel them.")
                        if pending and bg_mode != "continue":
                            _cancel_queue_jobs(queue_state, drafts_dir, target_listing_id="all", mark_skipped=False)
                        background = bool(queue_state["active"] or queue_state["jobs"])
                        state["action"] = action
                        if background:
                            state["continue_in_background"] = True
                            state["window_closed_only"] = True
                            message = "Closing review. The results will be saved after the current form work ends."
                        else:
                            finish_review()
                            state["closing"] = True
                            message = "Review saved."
                            if _revisions.listener_is_active(feedback_session) and action in {"done", "request_ai_edits"}:
                                message = "Review saved. Notes and results will go to your chat."
                        self._send_json(HTTPStatus.OK, {"ok": True, "closing_window": True, "message": message})
                        if not background:
                            state["done_event"].set()
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API action."})
            except (ValueError, KeyError, IndexError, OSError, smtplib.SMTPException) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    server = ThreadingHTTPServer(("127.0.0.1", 0), ReviewHandler)
    return server, state


def _review_receipts(profile_dir: Path) -> set[tuple[str, str, str]]:
    path = profile_dir / "sent_log.local.json"
    if not path.exists():
        return set()
    return {(str(row.get("listing_id") or ""), str(row.get("message_id") or ""), str(row.get("sent_at") or ""))
            for row in json.loads(path.read_text(encoding="utf-8"))}


def _review_summary(
    profile_dir: Path, drafts: list[dict[str, Any]], initial_receipts: set[tuple[str, str, str]],
    action: str, form_results: dict[str, Any],
) -> dict[str, Any]:
    dealers = {str(draft["listing_id"]): draft.get("dealer_name", "") for draft in drafts}
    all_receipts = _review_receipts(profile_dir)
    receipted = {lid for lid, _, _ in all_receipts}
    rows = []
    for draft in drafts:
        lid = str(draft["listing_id"])
        status = draft.get("status")
        if status not in {"sent", "skipped"}:
            status = "approved_unsent" if draft.get("approved") else "unapproved"
        unconfirmed = (bool(draft.get("email_attempt_id")) or (status == "sent" and lid not in receipted and not draft.get("reply_history"))
                       or form_results.get(lid, {}).get("status") in {"failed", "timeout", "blocked", "captcha"})
        rows.append({"listing_id": lid, "dealer_name": dealers[lid], "status": status, "delivery_unconfirmed": unconfirmed})
    receipts = all_receipts - initial_receipts
    return {
        "action": action, "drafts": rows,
        "sent_count": sum(row["status"] == "sent" for row in rows),
        "approved_count": sum(row["status"] == "approved_unsent" for row in rows),
        "unapproved_count": sum(row["status"] == "unapproved" for row in rows),
        "skipped_count": sum(row["status"] == "skipped" for row in rows),
        "sent_this_review": [{"listing_id": lid, "dealer_name": dealers.get(lid, ""), "sent_at": sent_at,
                             "channel": "email" if message_id else "form" if form_results.get(lid, {}).get("submitted") else "recorded"}
                             for lid, message_id, sent_at in sorted(receipts, key=lambda item: (item[2], item[0]))],
        "form_results": {lid: result["status"] for lid, result in form_results.items()},
    }


def _pending_revision_notes(drafts: list[dict[str, Any]]) -> dict[str, str]:
    notes = {}
    for draft in drafts:
        note = str(draft.get("ai_revision_note") or "").strip()
        if note and draft.get("status") not in {"sent", "skipped"}:
            notes[str(draft["listing_id"])] = note
    return notes


def _cmd_feedback_done(args: argparse.Namespace) -> int:
    notes = _pending_revision_notes([draft for _, draft in load_drafts(args.drafts_dir)])
    result = _revisions.finish_revision(args.drafts_dir, notes)
    sys.stdout.write(json.dumps(result) + "\n")
    return 1 if result["pending"] else 0


def _run_review_window(
    args: argparse.Namespace, feedback_session: str, *, on_open: Callable[[], None] | None = None,
) -> str:
    open_window = not args.no_open and not args.self_test
    server, state = _create_review_server(args.profile_dir, args.drafts_dir, feedback_session, owned_window=open_window)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    session_file = args.drafts_dir / ".ui_session.json"
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    app_open = False
    atexit_close = state.get("close_opened_tabs")
    if callable(atexit_close):
        atexit.register(atexit_close)

    def close_app() -> None:
        nonlocal app_open
        if app_open:
            app_open = False
            try:
                _close_stale_review_windows(_review_window_title(port))
            except ValueError as exc:
                sys.stderr.write(f"Could not close the review window: {exc}\n")

    try:
        if args.self_test:
            with urllib.request.urlopen(url, timeout=5) as resp_html:
                html_code = resp_html.status
            with urllib.request.urlopen(f"{url}api/state", timeout=5) as resp_state:
                state_payload = json.loads(resp_state.read().decode("utf-8"))
            sys.stdout.write(
                f"Self-test passed: HTTP {html_code}, drafts={len(state_payload.get('drafts', []))}\n"
            )
            return "self_test"

        if open_window:
            app_open = _launch_app_window(url)
        launch_id = os.environ.get("CARFINDER_REVIEW_LAUNCH", "")
        session_file.write_text(json.dumps({"port": port, "pid": os.getpid(), "launch_id": launch_id}), encoding="utf-8")
        if on_open:
            on_open()
        sys.stdout.write(f"Quote review window open at {url}\n")
        sys.stdout.flush()

        while not state["done_event"].wait(timeout=0.5):
            if state["continue_in_background"]:
                close_app()
                if callable(atexit_close):
                    atexit_close()
                continue
            if (
                not state["work_in_progress"]()
                and state["seen_client"]
                and int(state["active_streams"]) <= 0
                and (time.monotonic() - state["last_ping"] > 4.0)
            ):
                state["action"] = "window_closed"
                if state["queue_state"]["active"] or state["queue_state"]["jobs"]:
                    state["continue_in_background"] = True
                    continue
                state["finish_review"]()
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
        inspect_state = state.get("inspect_state")
        if isinstance(inspect_state, dict):
            inspect_state["stop_worker"].set()
            inspect_state["wakeup"].set()
        state["closing"] = True
        close_app()
        if callable(atexit_close):
            atexit.unregister(atexit_close)
            atexit_close()
        server.shutdown()
        server.server_close()
        if _review_marker(session_file).get("port") == port:
            session_file.unlink(missing_ok=True)

    if "result" in state:
        sys.stdout.write(json.dumps(state["result"], indent=2) + "\n")
    sys.stdout.flush()
    return str(state["action"])


def _review_marker(session_file: Path) -> dict[str, Any]:
    try:
        marker = json.loads(session_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return marker if isinstance(marker, dict) else {}


def _existing_review_url(session_file: Path, *, launch_id: str = "") -> str:
    marker = _review_marker(session_file)
    if launch_id and marker.get("launch_id") != launch_id:
        return ""
    port = marker.get("port")
    if not isinstance(port, int) or not 0 < port <= 65535:
        return ""
    url = f"http://127.0.0.1:{port}/"
    try:
        with urllib.request.urlopen(f"{url}outreach_ui.js", timeout=0.5) as response:
            script = response.read(32768)
            if b"Quote Email Review" in script and b"btn-approve-all" in script:
                return url
    except OSError:
        return ""
    return ""


def _request_review_stop(url: str, *, replacing: bool) -> None:
    def post_stop(route: str) -> None:
        request = urllib.request.Request(
            f"{url}api/{route}", data=b"{}", headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(request, timeout=3):
            return

    try:
        if not replacing:
            post_stop("shutdown")
            return
        try:
            post_stop("replace")
        except urllib.error.HTTPError as exc:
            if exc.code != HTTPStatus.NOT_FOUND:
                raise
            with urllib.request.urlopen(f"{url}api/state", timeout=3) as response:
                queue = json.load(response).get("queue") or {}
            if queue.get("active") or queue.get("queued"):
                raise ValueError("Wait for the old review's form submissions to finish before reopening.") from exc
            post_stop("shutdown")
    except urllib.error.HTTPError as exc:
        with exc:
            message = json.load(exc).get("error", "The review window could not close.")
        raise ValueError(message) from exc


def _stop_review_session(session_file: Path, *, replacing: bool) -> bool:
    marker = _review_marker(session_file)
    url = _existing_review_url(session_file)
    if url:
        _request_review_stop(url, replacing=replacing)
        deadline = time.monotonic() + 8
        while _review_marker(session_file) == marker and time.monotonic() < deadline:
            time.sleep(0.08)
        if _review_marker(session_file) == marker and _existing_review_url(session_file) == url:
            raise ValueError("The old review could not save and close. Check that window before reopening.")
    if _review_marker(session_file) == marker:
        session_file.unlink(missing_ok=True)
    return bool(url)


def _close_stale_review_windows(title: str | None = None) -> None:
    if sys.platform != "win32":
        return
    user = ctypes.WinDLL("user32", use_last_error=True)
    visitor_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [visitor_type, wintypes.LPARAM]
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

    def windows() -> list[int]:
        matches: list[int] = []

        @visitor_type
        def visit(handle: int, _data: int) -> bool:
            caption = ctypes.create_unicode_buffer(128)
            window_class = ctypes.create_unicode_buffer(64)
            user.GetWindowTextW(handle, caption, len(caption))
            user.GetClassNameW(handle, window_class, len(window_class))
            match = caption.value == title if title is not None else re.fullmatch(r"CarFinder Quote Outreach(?: \(\d+\))?", caption.value)
            if match and window_class.value == "Chrome_WidgetWin_1":
                matches.append(handle)
            return True

        user.EnumWindows(visit, 0)
        return matches

    for handle in windows():
        user.PostMessageW(handle, 0x0010, 0, 0)
    deadline = time.monotonic() + 4
    while windows():
        if time.monotonic() >= deadline:
            raise ValueError("An older CarFinder window could not close. Close that window before reopening review.")
        time.sleep(0.08)


def _review_output_root() -> Path:
    return Path(__file__).resolve().parents[1] / "out"


@contextmanager
def _review_launch_gate(args: argparse.Namespace) -> Iterator[None]:
    directory = args.drafts_dir if args.no_open else _review_output_root()
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".review_launch.local.lock").open("a+b") as gate:
        deadline = time.monotonic() + 25
        while True:
            try:
                if sys.platform == "win32":
                    gate.seek(0)
                    msvcrt.locking(gate.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(gate.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise ValueError("Another CarFinder review is opening. Try again after it finishes.") from exc
                time.sleep(0.1)
        yield


def _replace_reviews(args: argparse.Namespace) -> None:
    session_files = {args.drafts_dir.resolve() / ".ui_session.json"}
    if not args.no_open:
        session_files.update(_review_output_root().glob("*/outreach_drafts/.ui_session.json"))
    for session_file in sorted(session_files):
        _stop_review_session(session_file, replacing=True)
    if not args.no_open:
        _close_stale_review_windows()


def _run_background_review(args: argparse.Namespace) -> int:
    session_file = args.drafts_dir / ".ui_session.json"

    command = [sys.executable, str(Path(__file__).resolve()), "review", str(args.profile_dir), str(args.drafts_dir)]
    if args.live_feedback:
        command.append("--live-feedback")
    if args.no_open:
        command.append("--no-open")
    log_path = args.drafts_dir / ".review_window.log"
    launch_id = uuid.uuid4().hex
    with log_path.open("w", encoding="utf-8") as log:
        process = _popen_detached(
            command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            env={**os.environ, "CARFINDER_REVIEW_LAUNCH": launch_id},
        )
    deadline = time.monotonic() + 10
    while process.poll() is None and time.monotonic() < deadline:
        url = _existing_review_url(session_file, launch_id=launch_id)
        if url:
            threading.Thread(target=process.wait, daemon=True).start()
            sys.stdout.write(f"Quote review window open at {url}\n")
            return 0
        time.sleep(0.1)
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=5)
    sys.stderr.write(f"Quote review did not start. See {log_path}.\n")
    return 1


def _cmd_review(args: argparse.Namespace) -> int:
    feedback_session = _revisions.current_session_id(args.drafts_dir) if args.live_feedback else ""
    if not args.background and (args.self_test or os.environ.get("CARFINDER_REVIEW_LAUNCH")):
        _run_review_window(args, feedback_session)
        return 0
    with ExitStack() as startup:
        try:
            startup.enter_context(_review_launch_gate(args))
            _replace_reviews(args)
        except (OSError, ValueError) as exc:
            sys.stderr.write(f"Could not replace the old review window: {exc}\n")
            return 1
        if args.background:
            return _run_background_review(args)
        _run_review_window(args, feedback_session, on_open=startup.close)
        return 0


def _cmd_close(args: argparse.Namespace) -> int:
    session_file = args.drafts_dir / ".ui_session.json"
    if not session_file.exists():
        sys.stdout.write("No active review window found.\n")
        return 0
    closed = _stop_review_session(session_file, replacing=False)
    sys.stdout.write("Closed active quote review window.\n" if closed else "Stale review session cleared.\n")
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
    p_edit.add_argument("--listing-id", default=None, help="Guard against editing the wrong listing")
    p_edit.add_argument("--resolve-note", action="store_true", help="Clear an applied buyer revision note")
    p_edit.add_argument("--mark-sent", action="store_true", help="Mark draft as sent manually and log receipt")
    p_edit.add_argument("--profile-dir", type=Path, default=None, help="Profile folder for recording sent receipt")

    p_send = sub.add_parser("send", help="Send approved drafts")
    p_send.add_argument("profile_dir", type=Path)
    p_send.add_argument("drafts_dir", type=Path)
    p_send.add_argument("--pick", type=int, nargs="+", default=None)
    p_send.add_argument("--approve-all", action="store_true")
    p_send.add_argument("--yes", action="store_true")

    p_attach = sub.add_parser("attach", help="Add a file to an unapproved outreach email")
    p_attach.add_argument("drafts_dir", type=Path)
    p_attach.add_argument("listing_id")
    p_attach.add_argument("file", type=Path)

    p_chk = sub.add_parser("check-replies", help="Check inbox for dealer replies and log quotes")
    p_chk.add_argument("profile_dir", type=Path)
    p_chk.add_argument("--drafts-dir", type=Path, default=None)

    p_docs = sub.add_parser("quote-files", help="Recover files and secure quote documents from matched dealer replies")
    p_docs.add_argument("profile_dir", type=Path)
    p_docs.add_argument("--drafts-dir", type=Path, default=None)
    p_docs.add_argument("--listing-id", action="append", default=[])

    p_rev = sub.add_parser("review", help="Launch interactive Mini GUI to review, edit, approve, and send emails")
    p_rev.add_argument("profile_dir", type=Path)
    p_rev.add_argument("drafts_dir", type=Path)
    p_rev.add_argument("--no-open", action="store_true", help="Serve locally without launching browser window")
    review_mode = p_rev.add_mutually_exclusive_group()
    review_mode.add_argument("--self-test", action="store_true", help="Run automated startup and health check then exit")
    review_mode.add_argument("--background", action="store_true", help="Open the review window without a terminal")
    p_rev.add_argument("--live-feedback", action="store_true", help="Deliver submitted revision notes to the active Pi chat")

    p_feedback = sub.add_parser("feedback-done", help="Acknowledge a review request after the applied notes are cleared")
    p_feedback.add_argument("drafts_dir", type=Path)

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
        "attach": _cmd_attach,
        "quote-files": _cmd_quote_files,
        "review": _cmd_review,
        "feedback-done": _cmd_feedback_done,
        "close": _cmd_close,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
