---
name: dealer-outreach
description: Walk through quote email drafts one by one for user edits/approval, recommend a dedicated car-shopping email, send only approved emails, and check replies on request.
---

# Dealer Outreach

Guide the buyer through reviewing, editing, approving, and sending quote emails one by one, using plain, non-technical language.

## Communication & Safety Rules

- Never expose technical terms (`SMTP`, `IMAP`, `env vars`, `JSON`, `TOML`, `CLI flags`) in chat with the user.
- Always recommend creating a fresh, dedicated car-shopping email account before signing in (and offer to open signup in the browser) so dealers cannot spam their main inbox and the AI never accesses their personal inbox.
- Before popping up or prompting for email sign-in, briefly tell the user what is about to open and why in plain words.
- Default to one-by-one approval: show Draft #1, wait for the user to approve sending, request edits, or skip, then proceed to Draft #2. Only send multiple or all drafts together when the user explicitly grants blanket permission.
- Do not continuously monitor the inbox. Only check for dealer replies when the user asks (unless they explicitly ask for ongoing monitoring).

## Workflow

1. Draft emails during analysis (`python -m carkit data/<profile> --draft-emails`). Each draft creates a readable preview (`.txt`) and a one-click mail draft (`.eml`).
2. Present drafts one at a time in chat (`show <index>`), allowing edits via `python scripts/mail_manager.py edit out/<profile>/outreach_drafts <index> ...` or generating more drafts (`--top 10` / `--all-drafts`).
3. When the user is ready to send, suggest creating a fresh email (`python scripts/mail_manager.py connect data/<profile> --open-signup`), explain briefly that a sign-in prompt will appear so approved emails can be sent from that address, and connect it locally.
4. Send only the individually approved draft (`python scripts/mail_manager.py send data/<profile> out/<profile>/outreach_drafts --pick 1 --yes`), or use `--approve-all` only after explicit blanket approval.
5. When the user asks to check for replies, run `python scripts/mail_manager.py check-replies data/<profile>` to log quoted numbers into `quotes.toml`, re-run `carkit`, and offer follow-up drafts.
