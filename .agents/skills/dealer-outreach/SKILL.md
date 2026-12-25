---
name: dealer-outreach
description: Manage quote email drafts, easy local email sign-in, per-email approval before sending, inbox reply parsing into quotes.toml, and dealer follow-ups.
---

# Dealer Outreach

Guide the buyer through reviewing, editing, approving, and sending quote emails, then monitor replies and suggest follow-ups using plain, non-technical language.

## Communication & Safety Rules

- Never expose technical terms (`SMTP`, `IMAP`, `env vars`, `JSON`, `TOML`, `CLI flags`) in chat with the user.
- Require explicit user approval for each individual email before sending, unless the user explicitly gives blanket permission (e.g., `"send all of them"`).
- Always let the user edit any draft in plain language (`"change #2 to ask about cash pricing"`) or request more drafts (`--top 10` / `--all-drafts`).

## Workflow

1. Draft emails during analysis (`python -m carkit data/<profile> --draft-emails`). Each draft creates a readable preview (`.txt`) and a one-click mail draft (`.eml`).
2. Show numbered draft summaries with `python scripts/mail_manager.py list out/<profile>/outreach_drafts` or display full text with `show <index>`.
3. Edit drafts on request via `python scripts/mail_manager.py edit out/<profile>/outreach_drafts <index> ...`.
4. When the user wants to send emails directly, walk them through connecting their email once via `python scripts/mail_manager.py connect data/<profile>` (auto-configures Gmail, Outlook, Yahoo, iCloud; credentials stay local and gitignored). Alternatively, let them open the `.eml` drafts in their mail app.
5. Send only approved drafts (`python scripts/mail_manager.py send data/<profile> out/<profile>/outreach_drafts --pick 1 --yes`, or `--approve-all` only with explicit blanket permission).
6. Ask if they want inbox monitoring for dealer replies. Run `python scripts/mail_manager.py check-replies data/<profile>` to parse quoted OTD/selling/doc/add-on prices into `quotes.toml`, re-run `carkit`, and draft follow-up emails for missing breakdowns or counter-offers.
