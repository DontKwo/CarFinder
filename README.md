# CarFinder (`carkit`)

Evidence-based vehicle search, verification, and Out-The-Door (OTD) deal analyzer designed for AI assistants. Tell an AI `"help me find my new car"` inside this repository and it will interview you, verify trims and incentives, scrape real dealer listings, verify working URLs, rank deals by OTD cost, TCO, features, and distance, compute negotiation targets, and draft dealer quote emails.

## Core Principles

- Evidence over estimates: every spec, rebate, tax rate, and listing carries a verified source URL and retrieval date.
- Zero-guesswork listings: `scripts/verify_links.py` flags dead links, redirects, and soft-404 "sold" pages before ranking.
- Hard constraints with prune reasons: cars missing a must-have feature, over budget, or past max drive time are pruned with stated reasons.
- Privacy by default: `data/personal/` and `research/personal/` are gitignored; tracked fixtures use synthetic sample data only.

## Repository Layout

| Path | Purpose |
|---|---|
| `AGENTS.md` | Entry workflow instructions for any AI coding or research agent |
| `.agents/skills/` | Seven modular skills (`car-intake`, `car-research`, `listing-hunter`, `deal-analyzer`, `dealer-outreach`, `reply-monitor`, `dealer-negotiation`) |
| `carkit/` | Python 3.11+ standard-library OTD, loan, TCO, scoring, negotiation, sensitivity, and reporting engine |
| `scripts/` | Web scraper (`scrape_listing.py`), URL verifier (`verify_links.py`), outreach GUI & reply checker (`mail_manager.py`), web-form validator & auto-filler (`form_helper.py`) |
| `data/sample_profile/` | Public synthetic example scenario (`preferences.toml`, `market.toml`, `trims.toml`, `listings.toml`) |
| `docs/` | Complete automation architecture ([PLAN.md](docs/PLAN.md)) and schema reference ([DATA_SCHEMA.md](docs/DATA_SCHEMA.md)) |
| `tests/` | Unit and end-to-end tests |

## Quick Start

```bash
python -m carkit data/sample_profile
python -m unittest discover -s tests -t .
```

Outputs are written to `out/<profile>/` (`report.md`, `results.json`, `sources.md`, and `outreach_drafts/`).
