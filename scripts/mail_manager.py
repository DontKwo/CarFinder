"""Friendly email setup, draft viewer/editor, approval-gated sender, and reply monitor."""

import argparse
import email
import getpass
import imaplib
import json
import re
import smtplib
import ssl
import sys
import webbrowser
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any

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


def load_drafts(drafts_dir: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Load draft JSON files paired with their file paths."""
    return [(path, json.loads(path.read_text(encoding="utf-8"))) for path in sorted(drafts_dir.glob("*.json"))]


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
    cfg = json.loads(mail_config_path(args.profile_dir).read_text(encoding="utf-8"))
    drafts = load_drafts(args.drafts_dir)
    indices = list(range(1, len(drafts) + 1)) if args.approve_all else (args.pick or [])
    if not indices:
        sys.stdout.write("No drafts selected. Pass --pick <numbers> or --approve-all.\n")
        return 1

    sent_log = args.profile_dir / "sent_log.local.json"
    history: list[dict[str, Any]] = json.loads(sent_log.read_text(encoding="utf-8")) if sent_log.exists() else []
    for idx in indices:
        path, draft = drafts[idx - 1]
        if draft.get("status") == "sent":
            sys.stdout.write(f"Skipping #{idx}: already sent.\n")
            continue
        if not args.yes and not args.approve_all:
            reply = input(f"Send #{idx} to {draft.get('to_email')} ({draft['subject']})? [y/N]: ").strip().lower()
            if reply not in ("y", "yes"):
                sys.stdout.write(f"Skipped #{idx}.\n")
                continue
        msg_id = _send_email(cfg, draft)
        now = datetime.now(UTC).isoformat()
        draft["status"] = "sent"
        draft["sent_at"] = now
        draft["message_id"] = msg_id
        save_draft(path, draft)
        history.append({"listing_id": draft["listing_id"], "vin": draft.get("vin", ""), "to_email": draft["to_email"], "subject": draft["subject"], "sent_at": now})
        sys.stdout.write(f"Sent #{idx} to {draft['to_email']}.\n")
    sent_log.write_text(json.dumps(history, indent=2), encoding="utf-8")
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

    args = parser.parse_args(argv)
    handlers = {
        "connect": _cmd_connect,
        "list": _cmd_list,
        "show": _cmd_show,
        "edit": _cmd_edit,
        "send": _cmd_send,
        "check-replies": _cmd_check_replies,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
