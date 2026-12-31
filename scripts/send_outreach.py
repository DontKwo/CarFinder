"""Preview or dispatch dealer outreach email drafts via SMTP (dry-run by default)."""

import argparse
import importlib
import json
import os
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path

_form_helper = importlib.import_module("scripts.form_helper" if __package__ == "scripts" else "form_helper")
ssl_context = _form_helper.ssl_context


def load_drafts(drafts_dir: Path) -> list[dict[str, str]]:
    """Load JSON outreach draft files sorted by rank prefix."""
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(drafts_dir.glob("*.json"))]


def send_via_smtp(draft: dict[str, str]) -> None:
    """Transmit one outreach email using SMTP environment credentials."""
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASS"]
    sender = os.environ.get("FROM_EMAIL", user)
    recipient = draft.get("to_email", "").strip()
    if not recipient:
        raise ValueError(f"Missing dealer_email for listing {draft.get('listing_id')}")

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = draft["subject"]
    msg.set_content(draft["body"])

    ctx = ssl_context()
    with smtplib.SMTP_SSL(host, port, context=ctx) as server:
        server.login(user, password)
        server.send_message(msg)


def main(argv: list[str] | None = None) -> int:
    """Dry-run or send dealer quote request drafts."""
    parser = argparse.ArgumentParser(description="Preview or send dealer quote request emails.")
    parser.add_argument("drafts_dir", type=Path, help="Path to out/<profile>/outreach_drafts")
    parser.add_argument("--confirm-send", action="store_true", help="Actually send emails via SMTP env vars")
    args = parser.parse_args(argv)

    drafts = load_drafts(args.drafts_dir)
    if not drafts:
        sys.stdout.write(f"No draft JSON files found in {args.drafts_dir}\n")
        return 1

    if not args.confirm_send:
        for draft in drafts:
            sys.stdout.write(f"[DRY-RUN] To: {draft.get('to_email') or '<missing>'} | Subject: {draft['subject']}\n")
        sys.stdout.write("Re-run with --confirm-send and SMTP_* env vars set to transmit.\n")
        return 0

    for draft in drafts:
        send_via_smtp(draft)
        sys.stdout.write(f"[SENT] {draft['listing_id']} -> {draft['to_email']}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
