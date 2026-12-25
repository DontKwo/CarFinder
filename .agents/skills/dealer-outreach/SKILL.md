---
name: dealer-outreach
description: Walk through quote email drafts one by one for user edits/approval, recommend a dedicated car-shopping email, send only approved emails, and check replies on request.
---

# Dealer Outreach

Guide the buyer through reviewing, editing, approving, and sending quote emails using the pop-up Quote Outreach Mini GUI, using plain, non-technical language.

## Communication & Safety Rules

- Never expose technical terms (`SMTP`, `IMAP`, `env vars`, `JSON`, `TOML`, `CLI flags`) in chat with the user.
- Open the Quote Outreach Mini GUI automatically (`python scripts/mail_manager.py review data/<profile> out/<profile>/outreach_drafts`) instead of dumping all drafts into chat one by one, unless the user explicitly asks to review inside chat.
- Consolidate multiple vehicles at the same dealership (or addressed to the same dealer email) into a single combined quote email listing every matching VIN, stock number, model, link, and target rather than sending duplicate emails to the same dealer.
- Inside the Mini GUI (when at least one draft has a dealer email address), recommend a fresh dedicated car-shopping email account and offer 1-click browser buttons for account creation, turning on 2-Step Verification (needed before Google shows App Passwords), opening app-passcode setup, verifying/connecting login, or opening formatted drafts directly in Gmail Web without needing an app passcode. Never leave the user to hunt for signup or security pages alone.
- When no unsent drafts have a dealer email address (Contact Form Mode), do not prompt the user to connect an email account or show App Passcode setup; instead provide the editable Contact Info panel (`First Name`, `Last Name`, `Reply Email`, `Phone Number`, plus privacy checkboxes to omit the phone number from message text and only fill Phone boxes when a dealer marks `*Phone` required), silently run general backend form detection across all dealers, flag any dealer form requiring `*Phone` or a required consent checkbox, automatically condense multi-vehicle messages when a dealer form enforces a shorter character limit (`maxlength`), and present one single `Verify & Fill Form` action per draft opening an in-app Field Mapping Preview modal where the buyer chooses **Skip Dealer**, **Fill Only (Review in Browser)**, or (when no CAPTCHA/verification check blocks it) **Fill & Submit** (which runs Chrome headless on a sequential server-side queue with native alert/permission dialogs handled, frozen-page timeout checks + **Skip Frozen / Stop Current**, and a **Continue in Background & Close** vs **Cancel All & Close** prompt if closing while submissions are active).
- Rely on the built-in general form engine (`scripts/form_helper.py` + `scripts/mail_manager.py`) across arbitrary dealership templates (`autocomplete` attributes, wrapper labels, radio/select inputs, progressive CTA modals/tabs, embedded frame detection, post-fill validation checks with automatic message compaction, cookie-consent dismissal before modal clicks, settling page scripts before filling, dispatching `focusin`/`focusout` plus pre-submit AJAX/token readiness waits so DealerOn/async lead forms acquire fresh submission tokens before Submit is clicked, CDP JavaScript dialog auto-handling so site `alert()` errors never freeze headless Chrome, bounded per-dealer deadlines, and non-CAPTCHA submission). Never write one-off dealer-specific code hacks unless extending general engine rules cleanly.
- Guard draft edits and saves by exact `listing_id` on both UI and server (`/api/draft/update`) so switching drafts, editing contact preferences, or queueing submissions can never overwrite one dealership's vehicle text with another dealership's message. If a draft is unsent and `carkit` drafts need regeneration, regenerate unsent drafts cleanly without overwriting `sent` records.
- Always test dealer form mappings against character limits (`maxlength` / validation attributes) and verify strict field roles (`ZIP` numeric inputs before `Phone`, `Email` excluded from name fields, off-screen/honeypot fields skipped) so browser forms never fail with `"Character Limit Exceeded"` or swapped values.
- Always open listing pages and dealer contact form links in the user's normal default web browser rather than trapping links inside the compact review popup.
- Before popping up the review window or sign-in flow, briefly tell the user in plain words what is about to open and why.
- If the user asks in chat for draft changes while the Mini GUI is open, close it first (`python scripts/mail_manager.py close out/<profile>/outreach_drafts`), apply the requested edits cleanly, and re-open it. When the user clicks `Send Notes to AI & Close` inside the GUI, read the returned `ai_revisions`, update every flagged draft, and re-open the GUI automatically.
- Only send approved drafts (`--pick` / GUI confirmation modal, or `--approve-all` when explicitly authorized).
- Do not continuously monitor the inbox. Only check for dealer replies when the user asks (using the `reply-monitor` skill).

## Workflow

1. Draft emails during analysis (`python -m carkit data/<profile> --draft-emails`), populating `buyer_name` and optional `buyer_phone` from `preferences.toml`.
2. Pop up the Quote Outreach Mini GUI (`python scripts/mail_manager.py review data/<profile> out/<profile>/outreach_drafts`) so the user can review formatted emails side-by-side, verify exact dealer contact form box mappings + required fields + character limits in-app, update their Contact Info live, open or connect a dedicated email, approve/skip drafts, enter revision notes, and send or browser-fill approved requests.
3. Whenever the user requests revisions (either in chat or via `ai_revisions` returned when closing the GUI), run `close`, apply edits (`mail_manager.py edit`), and re-launch `review`.
4. When the user asks to check for replies, invoke `reply-monitor`: run `python scripts/mail_manager.py check-replies data/<profile>` (or parse pasted email replies), log written quotes into `quotes.toml`, re-run `carkit`, and draft Round 2 counter-offers.
